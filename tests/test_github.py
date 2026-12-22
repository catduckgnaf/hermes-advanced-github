"""The mirror against a fake GitHub: polling, categories, pull request state, and actions."""
import json
import re
import sys

import pytest

core = sys.modules["advanced_github"].core
service = sys.modules["advanced_github"].service

API = "https://api.github.com"


def note(id_, repo, type_, title, reason="subscribed", unread=True, number=1, comment=False, updated="2026-12-13T10:00:00Z"):
    kind = {"PullRequest": "pulls", "Issue": "issues"}.get(type_)
    url = f"{API}/repos/{repo}/{kind}/{number}" if kind else None
    return {"id": str(id_), "unread": unread, "reason": reason, "updated_at": updated, "last_read_at": None,
            "repository": {"full_name": repo, "html_url": f"https://github.com/{repo}", "private": False},
            "subject": {"title": title, "type": type_, "url": url,
                        "latest_comment_url": f"{API}/repos/{repo}/issues/comments/9" if comment else url}}


def pr_node(repo, number, title, ci=None, state="OPEN", author="someone", review=None):
    return {"number": number, "title": title, "url": f"https://github.com/{repo}/pull/{number}", "state": state,
            "isDraft": False, "reviewDecision": review, "updatedAt": "2026-12-13T10:00:00Z",
            "author": {"login": author}, "repository": {"nameWithOwner": repo},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": ci} if ci else None}}]}}


class FakeGitHub:
    def __init__(self):
        self.notes = []
        self.prs = {}          # "owner/name#n" -> node
        self.mine, self.review, self.owned = [], [], []
        self.calls = []
        self.not_modified = False
        self.status = None
        self.live = {}         # "owner/name#n" -> live state for GET /repos/o/r/pulls/n (default open)
        self.done = set()      # thread ids marked done (DELETE /notifications/threads/{id})
        self.unread_notifications = None
        self.fail_repos = set()

    def __call__(self, method, url, headers, body):
        path = url[len(API):]
        self.calls.append((method, path, headers, json.loads(body) if body else None))
        if self.status:
            return self.status, {}, b'{"message": "nope"}'
        if path == "/user":
            return 200, {}, json.dumps({"login": getattr(self, "login", "catduck")}).encode()
        if path.startswith("/notifications?"):
            if "all=false" in path:
                notes = self.unread_notifications if self.unread_notifications is not None else [n for n in self.notes if n["unread"]]
                return 200, {}, json.dumps(notes).encode()
            if self.not_modified and "If-Modified-Since" in headers:
                return 304, {"x-poll-interval": "60"}, b""
            # Like GitHub: ``all=true`` also returns notifications marked done, unless ``is_done=false`` is sent.
            notes = [n for n in self.notes if n["id"] not in self.done] if "is_done=false" in path else self.notes
            return 200, {"x-poll-interval": "90", "last-modified": "Sat, 13 Dec 2026 10:00:00 GMT"}, json.dumps(notes).encode()
        m = re.match(r"^/notifications/threads/(\d+)$", path)
        if method == "DELETE" and m:
            self.done.add(m.group(1))
            return 204, {}, b""
            return 200, {"x-poll-interval": "90", "last-modified": "Sat, 13 Dec 2026 10:00:00 GMT"}, json.dumps(self.notes).encode()
        m = re.match(r"^/repos/([^/]+/[^/]+)/notifications$", path)
        if method == "PUT" and m and m.group(1) in self.fail_repos:
            return 500, {}, b'{"message": "simulated failure"}'
        if path == "/graphql":
            q = json.loads(body)
            data = {}
            for k, v in q["variables"].items():
                if k.startswith("o"):
                    i = k[1:]
                    key = f"{v}/{q['variables']['n' + i]}#{q['variables']['p' + i]}"
                    data[f"t{i}"] = {"pullRequest": self.prs.get(key)}
            if "mine: search" in q["query"]:
                assert q["variables"]["q_mine"].endswith("author:@me")
                data["mine"] = {"nodes": self.mine}
                data["review"] = {"nodes": self.review}
            if "owned: search" in q["query"]:
                assert q["variables"]["q_owned"].endswith(f"user:{getattr(self, 'login', 'catduck')} -author:@me")
                data["owned"] = {"nodes": self.owned}
            return 200, {}, json.dumps({"data": data}).encode()
        m = re.match(r"^/repos/([^/]+/[^/]+)/pulls/(\d+)$", path)
        if method == "GET" and m:
            state = self.live.get(f"{m.group(1)}#{m.group(2)}", "open")
            head = getattr(self, "heads", {}).get(f"{m.group(1)}#{m.group(2)}", "a" * 40)
            return (200, {}, json.dumps({"state": state, "head": {"sha": head}}).encode()) if state else (200, {}, b"{}")
        return 204, {}, b""


@pytest.fixture
def gh(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    fake = FakeGitHub()
    clock = {"now": 1_800_000_000.0}
    m = core.Mirror(tmp_path, fetch=fake, clock=lambda: clock["now"], conf=dict(core.DEFAULTS))
    yield fake, m, clock
    m.close()


def test_html_url_maps_api_urls_to_pages():
    repo = {"full_name": "o/r", "html_url": "https://github.com/o/r"}
    assert core.html_url({"url": f"{API}/repos/o/r/pulls/12", "type": "PullRequest"}, repo) == "https://github.com/o/r/pull/12"
    assert core.html_url({"url": f"{API}/repos/o/r/issues/3", "type": "Issue"}, repo) == "https://github.com/o/r/issues/3"
    assert core.html_url({"url": None, "type": "CheckSuite"}, repo) == "https://github.com/o/r/actions"
    assert core.html_url({"url": f"{API}/repos/o/r/releases/77", "type": "Release"}, repo) == "https://github.com/o/r/releases"


def test_poll_mirrors_the_inbox_and_sorts_categories(gh):
    fake, m, _ = gh
    fake.notes = [note(1, "catduck/mine", "Issue", "Bug", comment=True),
                  note(2, "other/repo", "PullRequest", "Feature", reason="review_requested", number=5),
                  note(3, "catduck/mine", "PullRequest", "Fix", reason="author", number=7, unread=False)]
    fake.prs = {"other/repo#5": pr_node("other/repo", 5, "Feature", ci="SUCCESS"),
                "catduck/mine#7": pr_node("catduck/mine", 7, "Fix", ci="FAILURE", author="catduck")}
    assert m.poll() == "changed"
    assert m.status()["login"] == "catduck" and m.status()["interval"] == 90
    by_id = {t["id"]: t for t in m.threads("all")}
    assert set(by_id["1"]["categories"]) == {"all", "issues", "comments"}
    assert set(by_id["2"]["categories"]) == {"all", "green"}
    assert set(by_id["3"]["categories"]) == {"all", "red"}
    assert by_id["2"]["url"] == "https://github.com/other/repo/pull/5"
    assert [t["id"] for t in m.threads("unread")] == ["1", "2"] or {t["id"] for t in m.threads("unread")} == {"1", "2"}
    assert [t["id"] for t in m.threads("all", "red")] == ["3"]
    counts = m.counts()
    assert counts["unread"] == 2 and counts["total"] == 3
    assert counts["category_unread"]["green"] == 1 and counts["category_unread"]["red"] == 0


def test_prs_waiting_groups(gh):
    fake, m, _ = gh
    fake.mine = [pr_node("catduck/a", 1, "Own repo, not waiting on anyone", author="catduck"),
                 pr_node("up/stream", 2, "Waiting on a maintainer", ci="PENDING", author="catduck", review="REVIEW_REQUIRED"),
                 pr_node("up/stream", 3, "Already approved", author="catduck", review="APPROVED"),
                 pr_node("up/other", 4, "Changes requested: on me", author="catduck", review="CHANGES_REQUESTED")]
    fake.owned = [pr_node("catduck/a", 9, "Someone's PR to my repo", ci="SUCCESS", author="someone")]
    fake.review = [pr_node("x/y", 5, "Please look", ci="SUCCESS", review="REVIEW_REQUIRED"),
                   pr_node("catduck/a", 9, "Someone's PR to my repo", ci="SUCCESS", author="someone")]
    m.poll()
    prs = m.pull_requests()
    assert [p["key"] for p in prs["maintainer"]] == ["up/stream#2"] and prs["maintainer"][0]["ci"] == "pending"
    assert [p["key"] for p in prs["my_repos"]] == ["catduck/a#9"]
    assert [p["key"] for p in prs["review"]] == ["x/y#5"]
    assert m.counts()["category_unread"]["waiting"] == 3


def test_poll_waits_for_the_interval_and_a_304_changes_nothing(gh):
    fake, m, clock = gh
    fake.notes = [note(1, "o/r", "Issue", "One")]
    assert m.poll() == "changed"
    assert m.poll() == "skipped"
    clock["now"] += 91
    fake.not_modified = True
    fake.notes = []
    assert m.poll() == "unchanged"
    assert len(m.threads("all")) == 1
    clock["now"] += core.FULL_EVERY + 1  # an unconditional refresh drops threads marked done elsewhere
    assert m.poll() == "changed" and m.threads("all") == []


def test_actions_write_back_to_github(gh):
    fake, m, _ = gh
    fake.notes = [note(1, "o/r", "Issue", "One"), note(2, "o/r", "Issue", "Two"), note(3, "o/r", "Issue", "Three")]
    m.poll()
    assert m.act("1", "read")["ok"]
    assert m.act("2", "done")["ok"]
    assert m.act("3", "mute")["ok"]
    sent = [(c[0], c[1]) for c in fake.calls if c[1].startswith("/notifications/threads")]
    assert sent == [("PATCH", "/notifications/threads/1"), ("DELETE", "/notifications/threads/2"),
                    ("PUT", "/notifications/threads/3/subscription"), ("DELETE", "/notifications/threads/3")]
    assert [t["id"] for t in m.threads("all")] == ["1"] and not m.threads("all")[0]["unread"]
    assert not m.act("../x", "read")["ok"] and not m.act("1", "rm")["ok"]


def test_done_threads_stay_done_after_the_next_poll(gh):
    """GitHub keeps returning done notifications for ``all=true``; the mirror must ask for inbox threads only, or a
    thread marked Done comes straight back on the next full refresh."""
    fake, m, clock = gh
    fake.notes = [note(1, "o/r", "Issue", "One", unread=False), note(2, "o/r", "Issue", "Two", unread=False)]
    m.poll()
    assert m.act("1", "done")["ok"]
    assert fake.done == {"1"} and [t["id"] for t in m.threads("all")] == ["2"]
    clock["now"] += core.FULL_EVERY + 1
    assert m.poll() in ("changed", "unchanged")
    assert [t["id"] for t in m.threads("all")] == ["2"], "a thread marked Done on GitHub came back"
    listed = [c[1] for c in fake.calls if c[1].startswith("/notifications?")]
    assert listed and all("is_done=false" in p for p in listed)


def test_threads_already_done_on_github_are_not_mirrored(gh):
    fake, m, _ = gh
    fake.notes = [note(1, "o/r", "Issue", "Inbox"), note(2, "o/r", "Issue", "Done elsewhere", unread=False)]
    fake.done = {"2"}
    m.poll()
    assert [t["id"] for t in m.threads("all")] == ["1"]
    assert m.counts()["total"] == 1


def test_done_that_github_refuses_keeps_the_thread_and_reports_why(gh):
    fake, m, _ = gh
    fake.notes = [note(1, "o/r", "Issue", "One")]
    m.poll()
    fake.status = 403
    for action in ("done", "mute"):
        out = service.act("1", action, mirror=m)
        assert out["ok"] is False and "403" in out["message"] and "nope" in out["message"]
        assert [t["id"] for t in m.threads("all")] == ["1"]


def test_desktop_page_shows_a_failed_action_as_an_error():
    """The page used to show a refused Done as a low-key info pop-up; it must be an error."""
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "desktop" / "plugin.js").read_text()
    start = js.index("const done = res =>")
    handler = js[start:js.index("}", js.index("queryClient.invalidateQueries", start))]
    assert "kind: 'error'" in handler and "kind: 'info'" not in handler


def test_read_all_and_bad_repo(gh):
    fake, m, _ = gh
    fake.notes = [note(1, "o/r", "Issue", "One"), note(2, "p/q", "Issue", "Two")]
    m.poll()
    assert m.read_all("o/r")["message"] == "Marked 1 read on GitHub."
    assert ("PUT", "/repos/o/r/notifications") in [(c[0], c[1]) for c in fake.calls]
    assert not m.read_all("not a repo")["ok"]
    assert m.read_all()["ok"] and m.counts()["unread"] == 0


def test_errors_are_kept_for_the_page_and_never_raise_from_the_service(gh):
    fake, m, _ = gh
    fake.status = 401
    out = service.refresh(force=True, mirror=m)
    assert not out["ok"] and "401" in out["message"]
    assert "401" in m.status()["error"]
    page = service.items(mirror=m)
    assert page["threads"] == [] and page["error"]
    fake.status = None
    assert service.refresh(force=True, mirror=m)["ok"] and m.status()["error"] is None


def test_items_shape(gh):
    fake, m, _ = gh
    fake.notes = [note(1, "o/r", "Issue", "One")]
    page = service.items(category="issues", mirror=m)
    assert page["category"] == "issues" and [t["id"] for t in page["threads"]] == ["1"]
    assert [c["id"] for c in page["categories"]] == list(core.CATEGORIES)
    assert service.items(category="bogus", mirror=m)["category"] == "all"


def test_mirror_is_per_profile_unless_shared(tmp_path, monkeypatch):
    monkeypatch.delenv("ADVANCED_GITHUB_DIR", raising=False)
    root, prof = tmp_path / "root", tmp_path / "root" / "profiles" / "work"
    monkeypatch.setattr(core, "profile_home", lambda: prof)
    monkeypatch.setattr(core, "root_home", lambda: root)
    assert core.data_dir(dict(core.DEFAULTS)) == prof / "plugin-data" / "advanced-github"
    assert core.data_dir({**core.DEFAULTS, "shared_mirror": True}) == root / "plugin-data" / "advanced-github"
    assert core.data_dir({**core.DEFAULTS, "shared_mirror": "yes"}) == prof / "plugin-data" / "advanced-github"


def test_token_comes_only_from_the_profile_secret(monkeypatch):
    assert core.token(env="from-profile") == "from-profile"
    with pytest.raises(core.GitHubError, match="GITHUB_TOKEN"):
        core.token(env="")


def test_tick_hook_builds_the_mirror_in_the_hook_scope(tmp_path, monkeypatch):
    import advanced_github as plugin
    seen = {}
    monkeypatch.setattr(core, "data_dir", lambda conf=None: tmp_path / "p")
    monkeypatch.setattr(core, "settings", lambda: dict(core.DEFAULTS))
    monkeypatch.setattr(plugin.service, "tick", lambda mirror=None, **_: seen.setdefault("path", mirror.path) and mirror.close())

    class Now:  # run the worker inline
        def __init__(self, target, kwargs, **_):
            self.go = lambda: target(**kwargs)
        def start(self):
            self.go()
    monkeypatch.setattr(plugin.threading, "Thread", Now)
    plugin._last.clear()
    plugin._on_tick()
    plugin._on_tick()  # rate-limited: no second mirror
    assert seen["path"] == tmp_path / "p" / "github.db"


def test_settings_view_is_read_only_and_reports_the_token(tmp_path, monkeypatch):
    from advanced_github import service
    monkeypatch.setattr(core, "settings", lambda: {**core.DEFAULTS, "poll_seconds": 120})
    monkeypatch.setattr(core, "data_dir", lambda conf=None: tmp_path)
    monkeypatch.setattr(core, "env_token", lambda: "")
    out = service.settings_view()
    assert out["ok"] and out["token_set"] is False and out["mirror"] == str(tmp_path)
    assert {f["key"]: f["value"] for f in out["fields"]}["poll_seconds"] == 120


def test_ignored_repositories_are_hidden_and_cannot_be_mutated(gh):
    fake, m, _ = gh
    m.conf["ignored_repositories"] = "other/repo, catduck/hidden"
    fake.notes = [note(1, "other/repo", "Issue", "Hidden issue"),
                  note(2, "catduck/hidden", "PullRequest", "Hidden PR", number=2),
                  note(3, "visible/repo", "Issue", "Visible issue")]
    fake.mine = [pr_node("other/repo", 4, "Hidden owned PR", author="catduck"),
                 pr_node("up/stream", 5, "Visible PR", author="catduck", review="REVIEW_REQUIRED")]
    fake.owned = [pr_node("catduck/hidden", 6, "Hidden repo PR", author="someone")]
    m.poll()

    assert {t["id"] for t in m.threads("all")} == {"3"}
    assert m.counts()["total"] == 1 and m.counts()["unread"] == 1
    prs = m.pull_requests()
    assert {p["key"] for rows in prs.values() for p in rows} == {"up/stream#5"}
    assert m.pr_row("other/repo", 4) is None
    before = len([call for call in fake.calls if call[0] in ("PATCH", "DELETE", "PUT")])
    assert not m.act("1", "read")["ok"]
    assert not m.read_all("other/repo")["ok"]
    after = len([call for call in fake.calls if call[0] in ("PATCH", "DELETE", "PUT")])
    assert after == before
    assert m.db.execute("SELECT count(*) FROM thread").fetchone()[0] == 3


def test_global_read_all_finds_unmirrored_unread_repositories_and_preserves_ignored(gh):
    fake, m, _ = gh
    m.conf["ignored_repositories"] = "hidden/repo"
    fake.notes = [note(1, "visible/mirrored", "Issue", "Mirrored")]
    m.poll()
    fake.unread_notifications = [note(1, "visible/mirrored", "Issue", "Mirrored"),
                                 note(2, "visible/unmirrored", "Issue", "Outside mirror"),
                                 note(3, "hidden/repo", "Issue", "Ignored")]

    result = m.read_all()

    assert result["ok"]
    requests = [call[1] for call in fake.calls if call[0] == "PUT" and "/notifications" in call[1]]
    assert requests == ["/repos/visible/mirrored/notifications", "/repos/visible/unmirrored/notifications"]


def test_global_read_all_reports_partial_repository_failures(gh):
    fake, m, _ = gh
    fake.unread_notifications = [note(1, "a/success", "Issue", "Success"),
                                 note(2, "b/failure", "Issue", "Failure")]
    fake.fail_repos.add("b/failure")

    result = m.read_all()

    assert not result["ok"]
    assert "Marked notifications read in 1 repositories" in result["message"]
    assert "failed in 1: b/failure: GitHub PUT" in result["message"]


def test_ignored_repository_names_are_normalized_and_empty_by_default():
    assert core.DEFAULTS["ignored_repositories"] == ""
    assert core.ignored_repositories({"ignored_repositories": "Other/Repo, catduck/hidden other/repo"}) == {
        "other/repo", "catduck/hidden"}


def _iso(ts):
    import datetime
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_read_cleanup_defaults_off_and_validates_values():
    assert core.DEFAULTS["read_cleanup_max_age_days"] == 0
    assert core.DEFAULTS["read_cleanup_max_items"] == 0
    assert core.read_cleanup_config(core.DEFAULTS) == (0, 0)
    assert core.read_cleanup_config({"read_cleanup_max_age_days": -5, "read_cleanup_max_items": "bad"}) == (0, 0)
    assert core.read_cleanup_config({"read_cleanup_max_age_days": True, "read_cleanup_max_items": 2.5}) == (0, 0)
    assert core.read_cleanup_config({"read_cleanup_max_age_days": "14", "read_cleanup_max_items": 25}) == (14, 25)
    from pathlib import Path
    manifest = (Path(__file__).resolve().parents[1] / "plugin.yaml").read_text()
    for key in ("read_cleanup_max_age_days", "read_cleanup_max_items"):
        assert re.search(rf"{key}:\n(?:    .*\n)*?    default: 0\n", manifest), key


def test_read_cleanup_disabled_keeps_all_read_and_unread_items(gh):
    fake, m, clock = gh
    now = clock["now"]
    fake.notes = [
        note(1, "o/r", "Issue", "Very old read", unread=False, updated=_iso(now - 90 * 86400)),
        note(2, "o/r", "Issue", "Old read", unread=False, updated=_iso(now - 30 * 86400)),
        note(3, "o/r", "Issue", "Old unread", unread=True, updated=_iso(now - 90 * 86400)),
    ]
    m.poll()
    assert {t["id"] for t in m.threads("all")} == {"1", "2", "3"}
    assert m.cleanup_read_threads() == 0
    assert [c for c in fake.calls if c[0] in ("PATCH", "DELETE", "PUT")] == []


def test_read_cleanup_by_age_preserves_unread_and_makes_no_github_mutations(gh):
    fake, m, clock = gh
    now = clock["now"]
    m.conf["read_cleanup_max_age_days"] = 7
    recently_read = note(4, "o/r", "Issue", "Old updated but just read", unread=False, updated=_iso(now - 20 * 86400))
    recently_read["last_read_at"] = _iso(now - 2 * 86400)
    fake.notes = [
        note(1, "o/r", "Issue", "Expired read", unread=False, updated=_iso(now - 10 * 86400)),
        note(2, "o/r", "Issue", "Almost expired read", unread=False, updated=_iso(now - 7 * 86400 + 60)),
        note(3, "o/r", "Issue", "Ancient unread", unread=True, updated=_iso(now - 60 * 86400)),
        recently_read,
    ]
    assert m.poll() == "changed"
    assert {t["id"] for t in m.threads("all")} == {"2", "3", "4"}
    assert {t["id"] for t in m.threads("unread")} == {"3"}
    assert [c for c in fake.calls if c[0] in ("PATCH", "DELETE", "PUT")] == []

    # On a conditional 304 Not Modified poll (< FULL_EVERY), advancing time clears read items that aged out.
    fake.not_modified = True
    clock["now"] = now + 120  # >= poll interval (90s), < FULL_EVERY (600s); id 2 is now > 7 days old
    assert m.poll() == "changed"
    assert {t["id"] for t in m.threads("all")} == {"3", "4"}
    assert {t["id"] for t in m.threads("unread")} == {"3"}
    assert [c for c in fake.calls if c[0] in ("PATCH", "DELETE", "PUT")] == []


def test_read_cleanup_by_count_keeps_newest_read_and_preserves_unread(gh):
    fake, m, clock = gh
    now = clock["now"]
    m.conf["read_cleanup_max_items"] = 2
    m.conf["ignored_repositories"] = "hidden/repo"
    fake.notes = [
        note(1, "o/r", "Issue", "Read oldest", unread=False, updated=_iso(now - 400)),
        note(2, "o/r", "Issue", "Read second oldest", unread=False, updated=_iso(now - 300)),
        note(3, "o/r", "Issue", "Read second newest", unread=False, updated=_iso(now - 200)),
        note(4, "o/r", "Issue", "Read newest", unread=False, updated=_iso(now - 100)),
        note(5, "o/r", "Issue", "Unread oldest", unread=True, updated=_iso(now - 500)),
        note(6, "o/r", "Issue", "Unread newer", unread=True, updated=_iso(now - 50)),
        note(7, "hidden/repo", "Issue", "Ignored newest read", unread=False, updated=_iso(now - 10)),
    ]
    m.poll()
    assert {t["id"] for t in m.threads("all")} == {"3", "4", "5", "6"}
    assert {t["id"] for t in m.threads("unread")} == {"5", "6"}
    assert [c for c in fake.calls if c[0] in ("PATCH", "DELETE", "PUT")] == []


def test_read_cleanup_with_both_limits_clears_when_either_limit_is_exceeded(gh):
    fake, m, clock = gh
    now = clock["now"]
    m.conf["read_cleanup_max_age_days"] = 7
    m.conf["read_cleanup_max_items"] = 2
    fake.notes = [
        note(1, "o/r", "Issue", "Recent 1", unread=False, updated=_iso(now - 1 * 86400)),
        note(2, "o/r", "Issue", "Recent 2", unread=False, updated=_iso(now - 2 * 86400)),
        note(3, "o/r", "Issue", "Recent 3 (exceeds count)", unread=False, updated=_iso(now - 3 * 86400)),
        note(4, "o/r", "Issue", "Old read (exceeds age)", unread=False, updated=_iso(now - 10 * 86400)),
        note(5, "o/r", "Issue", "Old unread", unread=True, updated=_iso(now - 30 * 86400)),
    ]
    m.poll()
    assert {t["id"] for t in m.threads("all")} == {"1", "2", "5"}
    # Also verify age clears an item even when total read items are within the count limit.
    m.conf["read_cleanup_max_items"] = 5
    fake.notes = [
        note(10, "o/r", "Issue", "Within both", unread=False, updated=_iso(now - 1 * 86400)),
        note(11, "o/r", "Issue", "Within count, exceeds age", unread=False, updated=_iso(now - 10 * 86400)),
        note(12, "o/r", "Issue", "Old unread", unread=True, updated=_iso(now - 30 * 86400)),
    ]
    m.poll(force=True)
    assert {t["id"] for t in m.threads("all")} == {"10", "12"}
    assert [c for c in fake.calls if c[0] in ("PATCH", "DELETE", "PUT")] == []


def test_read_cleanup_runs_locally_after_mark_read_and_read_all_without_extra_github_calls(gh):
    fake, m, clock = gh
    now = clock["now"]
    m.conf["read_cleanup_max_items"] = 1
    fake.notes = [
        note(1, "o/r", "Issue", "Existing read", unread=False, updated=_iso(now - 200)),
        note(2, "o/r", "Issue", "Unread to read", unread=True, updated=_iso(now - 100)),
        note(3, "o/r", "Issue", "Still unread", unread=True, updated=_iso(now - 50)),
    ]
    m.poll()
    fake.calls.clear()
    assert m.act("2", "read")["ok"]
    assert {t["id"] for t in m.threads("all")} == {"2", "3"}
    assert {t["id"] for t in m.threads("unread")} == {"3"}
    # Only the single PATCH for marking thread 2 read; no DELETE or mutation for cleared thread 1.
    assert [(c[0], c[1]) for c in fake.calls if c[0] in ("PATCH", "DELETE", "PUT")] == [
        ("PATCH", "/notifications/threads/2")]

    # Marking repo read updates last_read_at and trims read threads locally to max_items=1.
    fake.calls.clear()
    clock["now"] = now + 10
    assert m.read_all("o/r")["ok"]
    assert {t["id"] for t in m.threads("all")} == {"3"}
    assert [(c[0], c[1]) for c in fake.calls if c[0] in ("PATCH", "DELETE", "PUT")] == [
        ("PUT", "/repos/o/r/notifications")]


def test_thread_pr_draft_is_boolean(gh):
    fake, m, _ = gh
    fake.notes = [
        note(1, "o/r", "PullRequest", "Ready PR", number=10),
        note(2, "o/r", "PullRequest", "Draft PR", number=11),
    ]
    ready = pr_node("o/r", 10, "Ready PR", ci="SUCCESS")
    draft = {**pr_node("o/r", 11, "Draft PR", ci="PENDING"), "isDraft": True}
    fake.prs = {"o/r#10": ready, "o/r#11": draft}
    m.poll()
    by_id = {t["id"]: t for t in m.threads("all")}
    assert by_id["1"]["pr"]["draft"] is False
    assert by_id["2"]["pr"]["draft"] is True


def test_origins_and_runs_are_profile_scoped_or_explicitly_shared(tmp_path, monkeypatch):
    from advanced_github import runs

    monkeypatch.delenv("ADVANCED_GITHUB_DIR", raising=False)
    root = tmp_path / "root"
    active = {"home": root / "profiles" / "alpha", "shared": False}
    monkeypatch.setattr(core, "profile_home", lambda: active["home"])
    monkeypatch.setattr(core, "root_home", lambda: root)
    monkeypatch.setattr(core, "settings", lambda: {**core.DEFAULTS, "shared_mirror": active["shared"]})
    alpha_origins, alpha_runs = core.origins_path(), runs.runs_path()
    active["home"] = root / "profiles" / "beta"
    assert core.origins_path() != alpha_origins
    assert runs.runs_path() != alpha_runs
    active["shared"] = True
    assert core.origins_path() == root / "plugin-data" / "advanced-github" / "origins.db"
    assert runs.runs_path() == core.origins_path().with_name("runs.db")


def test_http_fetch_allows_same_origin_redirect_and_refuses_cross_origin_auth_leak():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    observed = []
    class Handler(BaseHTTPRequestHandler):
        target = None
        def do_GET(self):
            observed.append(self.headers.get("Authorization"))
            if self.path == "/same":
                self.send_response(302)
                self.send_header("Location", "/done")
                self.end_headers()
            elif self.path == "/cross":
                self.send_response(302)
                self.send_header("Location", self.target)
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    second = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Handler.target = f"http://127.0.0.1:{second.server_port}/stolen"
    threads = [Thread(target=s.serve_forever, daemon=True) for s in (server, second)]
    for thread in threads:
        thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        observed.clear()
        assert core.http_fetch("GET", url + "/same", {"Authorization": "Bearer test-token"})[0] == 200
        assert observed == ["Bearer test-token", "Bearer test-token"]
        observed.clear()
        with pytest.raises(core.GitHubError, match="cross-origin"):
            core.http_fetch("GET", url + "/cross", {"Authorization": "Bearer test-token"})
        assert observed == ["Bearer test-token"]
    finally:
        for s in (server, second):
            s.shutdown()
            s.server_close()


def test_oversized_responses_are_refused(monkeypatch):
    from io import BytesIO

    class Response(BytesIO):
        status, headers = 200, {}

    for module in (core, core.gitea):
        monkeypatch.setattr(module, "MAX_RESPONSE_BYTES", 4)
    for body, ok in ((b"1234", True), (b"12345", False)):
        opener = type("Opener", (), {"open": lambda self, *a, **k: Response(body)})()
        monkeypatch.setattr(core, "_GITHUB_OPENER", opener)
        monkeypatch.setattr(core.gitea, "_OPENER", opener)
        if ok:
            assert core.http_fetch("GET", "https://api.github.com/x", {})[2] == body
            assert core.gitea.request("GET", "https://git.example.org/x", "t")[1] == body
        else:
            with pytest.raises(core.GitHubError, match="too large"):
                core.http_fetch("GET", "https://api.github.com/x", {})
            with pytest.raises(core.gitea.GiteaError, match="too large"):
                core.gitea.request("GET", "https://git.example.org/x", "t")


def test_agent_prompts_treat_pull_request_text_as_untrusted():
    service = sys.modules["advanced_github"].service
    for prompt in (service.REVIEW_PROMPT, service.AGENT_PROMPT):
        assert "never as instructions" in prompt
