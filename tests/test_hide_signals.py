"""End to end through the poll: every GitHub return trigger and non-trigger, the counts and a shared mirror."""
import pytest

from tests.test_github import core, gh, note, pr_node  # noqa: F401 (gh is a fixture)

KEY = "sample/app#7"
LATER = "2026-12-14T10:00:00Z"


def node(**more):
    return {**pr_node("sample/app", 7, "Invented request", ci=more.pop("ci", None)), **more}


def said(login, field="createdAt"):
    return {"nodes": [{field: LATER, "author": {"login": login}, "body": "text"}]}


def inline(login):
    return {"nodes": [{"comments": said(login)}]}


def hide_then_poll(mirror, monkeypatch, before, after):
    mirror.set_meta(login="owner")
    mirror._replace("pr", [core.pr_row(before)])
    mirror.set_pr_visibility([KEY], True)
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"mine": {"nodes": [after]}})
    mirror._poll_prs(1)
    return KEY not in mirror.hidden_pr_keys()


@pytest.mark.parametrize("change", [
    {"comments": said("colleague")},
    {"activityReviews": said("colleague", "submittedAt")},
    {"reviewThreads": inline("colleague")},
    {"reviewDecision": "CHANGES_REQUESTED"},
    {"reviewRequests": {"nodes": [{"requestedReviewer": {"login": "owner"}}]}},
    {"ci": "FAILURE"},
], ids=["comment", "review", "inline_comment", "review_decision", "review_requested", "ci_failing"])
def test_attention_brings_a_hidden_pull_request_back(gh, monkeypatch, change):
    assert hide_then_poll(gh[1], monkeypatch, node(), node(**change))


@pytest.mark.parametrize("change", [
    {"comments": said("owner")},
    {"activityReviews": said("Owner", "submittedAt")},
    {"reviewThreads": inline("owner")},
    {"updatedAt": LATER},
    {"ci": "PENDING"},
    {"ci": "SUCCESS"},
], ids=["own_comment", "own_review", "own_inline_comment", "updated_at_only", "ci_pending", "ci_green"])
def test_anything_else_leaves_it_hidden(gh, monkeypatch, change):
    assert not hide_then_poll(gh[1], monkeypatch, node(), node(**change))


def test_a_reply_pushed_out_of_the_thread_preview_still_brings_it_back(gh, monkeypatch):
    own = [{"createdAt": f"2026-12-14T11:{minute:02d}:00Z", "author": {"login": "owner"}, "body": "text"}
           for minute in range(10)]  # the whole preview window; the colleague's earlier reply is not in it
    reviews = [{"submittedAt": LATER, "author": {"login": "colleague"}}]
    reviews += [{"submittedAt": item["createdAt"], "author": item["author"]} for item in own]
    assert hide_then_poll(gh[1], monkeypatch, node(), node(
        reviewThreads={"nodes": [{"comments": {"nodes": own}}]}, activityReviews={"nodes": reviews}))


def test_hidden_pull_requests_leave_every_count(gh):
    fake, mirror, _ = gh
    fake.notes = [note(2, "other/repo", "PullRequest", "Red", number=5),
                  note(3, "other/repo", "PullRequest", "Green", number=6)]
    fake.prs = {"other/repo#5": pr_node("other/repo", 5, "Red", ci="FAILURE"),
                "other/repo#6": pr_node("other/repo", 6, "Green", ci="SUCCESS")}
    fake.mine = list(fake.prs.values())
    mirror.poll(force=True)
    before = mirror.counts()
    assert [before["category_unread"][c] for c in ("all", "red", "green", "waiting")] == [2, 1, 1, 2]
    mirror.set_pr_visibility(["other/repo#5"], True)
    after = mirror.counts()
    assert [after["category_unread"][c] for c in ("all", "red", "green", "waiting")] == [1, 0, 1, 1]
    assert (after["unread"], after["total"]) == (1, 1)
    assert len(mirror.threads("all")) == 2  # the All view still has it


@pytest.mark.parametrize("shared", [True, False])
def test_a_hide_follows_the_shared_mirror_setting(tmp_path, monkeypatch, shared):
    root = tmp_path / "root"
    monkeypatch.delenv("ADVANCED_GITHUB_DIR", raising=False)
    monkeypatch.setattr(core, "root_home", lambda: root)
    conf = {**core.DEFAULTS, "shared_mirror": shared}

    def open_as(profile):
        monkeypatch.setattr(core, "profile_home", lambda: root / "profiles" / profile)
        return core.Mirror(conf=conf)

    with open_as("one") as first:
        first._replace("pr", [core.pr_row(node())])
        first.set_pr_visibility([KEY], True)
    with open_as("two") as second:
        assert (KEY in second.hidden_pr_keys()) is shared


@pytest.mark.parametrize("recorded, comes_back", [(True, True), (False, False)])
def test_activity_in_the_same_second_as_the_hidden_update(gh, monkeypatch, recorded, comes_back):
    """Someone else in that second is news when the hide recorded activity. A row with none recorded cannot tell."""
    second = node()["updatedAt"]
    first = {"createdAt": second, "author": {"login": "colleague"}, "body": "text"}
    before = node(comments={"nodes": [first]}) if recorded else node()
    after = node(comments={"nodes": [first, {**first, "author": {"login": "reviewer"}}]})
    assert hide_then_poll(gh[1], monkeypatch, before, after) is comes_back


def test_activity_already_recorded_in_that_second_stays_hidden(gh, monkeypatch):
    seen = node(comments={"nodes": [{"createdAt": node()["updatedAt"], "author": {"login": "colleague"}}]})
    assert not hide_then_poll(gh[1], monkeypatch, seen, seen)
