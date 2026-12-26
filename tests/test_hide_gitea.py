"""Hidden Gitea pull requests: what brings one back, what does not, and what a failed check leaves alone."""
import copy
import sys
from datetime import datetime, timezone

import pytest

from tests.test_gitea import _gitea_mirror, adapter, core

KEY = "gitea:team/app#4"
API = "https://api.example.test/api/v1"
HIDDEN_AT = 1_800_000_000


def at(seconds):
    return datetime.fromtimestamp(HIDDEN_AT + seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def by(login, seconds, **more):
    return {"user": {"login": login}, "created_at": at(seconds), "submitted_at": at(seconds), **more}


def review(ident, login, seconds, state="COMMENT", **more):
    return by(login, seconds, id=ident, state=state, comments_count=0, updated_at=at(seconds), **more)


def status(state, seconds):
    return {"status": state, "created_at": at(seconds), "updated_at": at(seconds)}


class FakeGitea:
    """One pull request as Gitea answers for it."""

    def __init__(self):
        self.pull = {"state": "open", "merged": False, "head": {"sha": "a" * 40}, "requested_reviewers": []}
        self.comments, self.reviews, self.inline, self.statuses = [], [], {}, []
        self.calls, self.fail = [], None

    def __call__(self, url, token):
        path, _, query = url[len(API):].partition("?")
        self.calls.append(path)
        if self.fail and self.fail in path:
            raise adapter.GiteaError("Gitea request failed: HTTP 403")
        first = "page=1" in query.split("&")
        if path.endswith("/status"):
            return {"statuses": copy.deepcopy(self.statuses) if first else None}
        if "/reviews/" in path:
            return copy.deepcopy(self.inline[int(path.split("/")[-2])])
        if path.endswith("/reviews"):
            return copy.deepcopy(self.reviews) if first else []
        if path.endswith("/comments"):
            return copy.deepcopy(self.comments)
        return copy.deepcopy(self.pull)


def rows(conclusion="success", numbers=(4,)):
    base = {"repo": "team/app", "unread": 1, "updated_at": float(HIDDEN_AT - 100), "last_read_at": None,
            "comment_url": "", "private": 1, "source": "Gitea", "url": "https://git.example.test/x"}
    out = []
    for n in numbers:
        api = f"{API}/repos/team/app/pulls/{n}"
        out += [dict(base, id=f"gitea:r:{n}", type="WorkflowRun", title="CI", reason=conclusion, api_url=api),
                # Gitea names a pull request notification's subject by its issue URL.
                dict(base, id=f"gitea:n:{n}", type="Pull", title="Change", reason="subscribed",
                     api_url=api.replace("/pulls/", "/issues/"))]
    return out


@pytest.fixture
def world(tmp_path, monkeypatch):
    fake, clock = FakeGitea(), {"now": float(HIDDEN_AT)}
    mirrors = []

    def make(conclusion="success", numbers=(4,)):
        mirror = _gitea_mirror(tmp_path, monkeypatch, rows(conclusion, numbers), login="Owner")
        monkeypatch.setattr(adapter, "fetch", fake)
        mirror.clock = lambda: clock["now"]
        mirrors.append(mirror)
        mirror.poll(force=True)
        return mirror

    yield fake, make
    for mirror in mirrors:
        mirror.close()


def hidden(mirror, key=KEY):
    return key in mirror.hidden_pr_keys()


def test_actions_runs_name_their_pull_request():
    run = {"id": 9, "conclusion": "failure", "repository": {"full_name": "team/app"}, "path": "ci.yml@refs/pull/4/head"}
    assert adapter._run(run, "https://git.example.test", API)["api_url"] == f"{API}/repos/team/app/pulls/4"
    pushed = {**run, "path": "ci.yml@refs/heads/fix", "pull_requests": [{"number": 5}]}
    assert adapter._run(pushed, "https://git.example.test", API)["api_url"] == f"{API}/repos/team/app/pulls/5"
    assert adapter._run({**run, "path": "ci.yml@refs/heads/main"}, "https://git.example.test", API)["api_url"] == ""


def test_hiding_removes_both_rows_from_the_counts_and_keeps_them_in_the_list(world):
    fake, make = world
    mirror = make("failure")
    before = mirror.counts()["category_unread"]
    assert mirror.set_pr_visibility([KEY], True) == [KEY]
    after = mirror.counts()["category_unread"]
    assert (before["red"] - after["red"], before["all"] - after["all"]) == (1, 2)
    shown = {t["id"]: t["pr"] for t in mirror.threads("all") if t["source"] == "Gitea"}
    assert [(p["key"], p["hidden"]) for p in shown.values()] == [(KEY, True)] * 2
    assert fake.calls == []  # hiding asks Gitea for nothing
    assert mirror.set_pr_visibility([KEY], False) == [KEY]
    assert mirror.counts()["category_unread"] == before
    mirror.poll(force=True)
    assert fake.calls == []  # nothing hidden, no extra request
    assert mirror.set_pr_visibility(["gitea:team/app#999"], True) == []


def unrelated(fake):
    """Everything the user does, and everything that needs nobody."""
    fake.comments = [by("owner", 60), by("colleague", -500)]
    fake.reviews = [review(1, "OWNER", 60), review(2, "colleague", -400), review(3, "colleague", 60, state="PENDING")]
    fake.pull["updated_at"] = at(90)
    fake.statuses = [status("pending", 60)]


def test_own_activity_new_commits_and_running_or_green_ci_leave_it_hidden(world):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    unrelated(fake)
    mirror.poll(force=True)
    assert hidden(mirror)
    fake.pull["head"]["sha"], fake.statuses = "b" * 40, [status("success", 120)]
    mirror.poll(force=True)
    assert hidden(mirror)


def other_comment(fake):
    fake.comments = [by("colleague", 60)]


def other_review(fake):
    fake.reviews = [review(1, "colleague", 60)]


def decision_dismissed(fake):
    fake.reviews = [review(1, "colleague", -400, state="APPROVED", dismissed=True) | {"updated_at": at(60)}]


def review_requested(fake):
    fake.pull["requested_reviewers"] = [{"login": "owner"}]
    fake.reviews = [review(1, "owner", 60, state="REQUEST_REVIEW")]


def ci_failed(fake):
    fake.statuses = [status("success", 30), status("failure", 60)]


@pytest.mark.parametrize("news", [other_comment, other_review, decision_dismissed, review_requested, ci_failed])
def test_the_first_check_after_the_hide_sees_what_happened_since(world, news):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    news(fake)
    mirror.poll(force=True)
    assert not hidden(mirror)


@pytest.mark.parametrize("news", [other_comment, other_review, decision_dismissed, review_requested, ci_failed])
def test_a_later_check_sees_what_changed_since_the_last(world, news):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    if news is decision_dismissed:
        fake.reviews = [review(1, "colleague", -400, state="APPROVED")]
    mirror.poll(force=True)
    assert hidden(mirror)
    news(fake)
    mirror.poll(force=True)
    assert not hidden(mirror)


def test_a_reply_added_to_an_old_review_is_seen(world):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    fake.reviews = [review(1, "colleague", -400) | {"comments_count": 1}]
    fake.inline = {1: [by("colleague", -400)]}
    mirror.poll(force=True)
    read = len([c for c in fake.calls if "/reviews/" in c])
    mirror.poll(force=True)
    assert hidden(mirror) and len([c for c in fake.calls if "/reviews/" in c]) == read  # same count: not read again
    fake.reviews[0]["comments_count"] = 2
    fake.inline[1].append(by("colleague", 60))
    mirror.poll(force=True)
    assert not hidden(mirror)


def test_what_was_already_true_at_the_hide_is_not_news(world):
    fake, make = world
    mirror = make("failure")
    fake.statuses = [status("failure", -100)]
    fake.pull["requested_reviewers"] = [{"login": "owner"}]
    fake.reviews = [review(1, "owner", -100, state="REQUEST_REVIEW"), review(2, "colleague", -50, state="REQUEST_CHANGES")]
    mirror.set_pr_visibility([KEY], True)
    mirror.poll(force=True)
    mirror.poll(force=True)
    assert hidden(mirror)
    fake.statuses = [status("success", 60)]
    mirror.poll(force=True)
    fake.statuses = [status("failure", 120)]  # failing again after a recovery is news
    mirror.poll(force=True)
    assert not hidden(mirror)


@pytest.mark.parametrize("change", [{"state": "closed"}, {"state": "closed", "merged": True}])
def test_a_merged_or_closed_pull_request_drops_the_hide(world, change):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    fake.pull.update(change)
    mirror.poll(force=True)
    assert not hidden(mirror)


@pytest.mark.parametrize("failing", ["/pulls/4", "/issues/4/comments", "/reviews", "/status"])
def test_a_refused_or_partial_answer_changes_nothing(world, failing):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    stored = mirror.db.execute("SELECT snapshot FROM pr_visibility").fetchone()[0]
    other_comment(fake)
    fake.fail = failing
    assert mirror.poll(force=True) in ("changed", "unchanged")
    assert hidden(mirror)
    assert mirror.db.execute("SELECT snapshot FROM pr_visibility").fetchone()[0] == stored
    assert "team/app#4 could not be checked" in mirror.status()["error"]
    fake.fail = None
    mirror.poll(force=True)  # the next poll tries again
    assert not hidden(mirror)


def test_an_unexpected_answer_is_not_a_closed_pull_request(world):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    fake.pull = {"message": "not found"}
    mirror.poll(force=True)
    assert hidden(mirror)


def test_the_checks_are_capped_and_reach_every_hidden_pull_request_in_turn(world, monkeypatch):
    fake, make = world
    monkeypatch.setattr(core, "GITEA_HIDDEN_PER_POLL", 2)
    mirror = make(numbers=(1, 2, 3, 4, 5))
    mirror.set_pr_visibility([f"gitea:team/app#{n}" for n in range(1, 6)], True)
    seen = []
    for _ in range(3):
        fake.calls.clear()
        mirror.poll(force=True)
        asked = {int(c.split("/")[-1]) for c in fake.calls if c.split("/")[-2] == "pulls"}
        assert len(asked) == 2
        seen += sorted(asked)
    assert set(seen) == {1, 2, 3, 4, 5}


def test_unhiding_and_hiding_again_during_a_check_is_not_overwritten(world, monkeypatch):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    other_comment(fake)
    real = adapter.pull_signals

    def rehide_meanwhile(*args, **kwargs):
        seen = real(*args, **kwargs)
        mirror.set_pr_visibility([KEY], False)
        mirror.set_pr_visibility([KEY], True)
        return seen

    monkeypatch.setattr(adapter, "pull_signals", rehide_meanwhile)
    mirror.poll(force=True)
    assert hidden(mirror)


def test_a_hide_survives_a_restart(world):
    fake, make = world
    make().set_pr_visibility([KEY], True)
    assert hidden(make())


@pytest.mark.parametrize("entries", [[], [review(1, "owner", 0, state="REQUEST_REVIEW")]], ids=["undated", "same_second"])
def test_a_request_not_dated_before_the_hide_brings_it_back(world, entries):
    fake, make = world
    mirror = make()
    mirror.set_pr_visibility([KEY], True)
    fake.pull["requested_reviewers"], fake.reviews = [{"login": "owner"}], entries
    mirror.poll(force=True)
    assert not hidden(mirror)


def test_a_review_requested_again_between_two_checks_is_seen(world):
    fake, make = world
    mirror = make()
    fake.pull["requested_reviewers"] = [{"login": "owner"}]
    fake.reviews = [review(1, "owner", -100, state="REQUEST_REVIEW")]
    mirror.set_pr_visibility([KEY], True)
    mirror.poll(force=True)
    assert hidden(mirror)
    fake.reviews = [review(2, "owner", 60, state="REQUEST_REVIEW")]
    mirror.poll(force=True)
    assert not hidden(mirror)
