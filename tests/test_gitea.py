"""Optional Gitea source normalization and mirror integration."""
import json
import sys

core = sys.modules["advanced_github"].core
adapter = core.gitea
REAL_LOGIN = adapter.login  # conftest stubs the lookup for every test; this is the real one


def fake_github(notes=()):
    def fetch(method, url, headers, body):
        if url.endswith("/user"):
            return 200, {}, b'{"login":"user"}'
        if "/notifications?" in url:
            return 200, {"x-poll-interval": "60"}, json.dumps(list(notes)).encode()
        if url.endswith("/graphql"):
            return 200, {}, b'{"data":{"mine":{"nodes":[]},"review":{"nodes":[]},"owned":{"nodes":[]}}}'
        return 204, {}, b""
    return fetch


def gh_note():
    return {"id": "1", "unread": True, "reason": "subscribed", "updated_at": "2026-12-21T12:00:00Z",
        "last_read_at": None, "repository": {"full_name": "owner/repo", "html_url": "https://github.com/owner/repo"},
        "subject": {"title": "Issue", "type": "Issue", "url": "https://api.github.com/repos/owner/repo/issues/1"}}


def test_gitea_normalizes_notification_and_completed_actions_links():
    note = {"id": 8, "unread": True, "reason": "review_requested", "updated_at": "2026-12-21T12:00:00Z",
        "repository": {"full_name": "team/app", "html_url": "http://internal/team/app", "private": True},
        "subject": {"type": "PullRequest", "title": "Fix", "url": "https://api.example.test/api/v1/repos/team/app/pulls/4"}}
    run = {"id": 99, "display_title": "CI failed", "status": "completed", "conclusion": "failure",
        "updated_at": "2026-12-21T12:01:00Z", "html_url": "http://internal/team/app/actions/runs/99",
        "repository": {"full_name": "team/app", "private": True}}
    rows = adapter.poll("https://api.example.test/api/v1", "https://git.example.test", "secret",
        lambda url, token: [note] if "/notifications?" in url else {"workflow_runs": [run]})
    assert [row["id"] for row in rows] == ["gitea:n:8", "gitea:r:99"]
    assert rows[0]["source"] == "Gitea" and rows[0]["url"] == "https://git.example.test/team/app/pulls/4"
    assert rows[1]["reason"] == "failure" and rows[1]["url"] == "https://git.example.test/team/app/actions/runs/99"
    assert core.categories(rows[1], {}) == ["all", "red"]


def test_optional_gitea_threads_share_categories_without_replacing_github(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "env_token", lambda: "github-token")
    gitea_rows = [{"id": "gitea:r:12", "repo": "team/app", "type": "WorkflowRun", "title": "CI passed",
        "reason": "success", "unread": 1, "updated_at": 1800000000.0, "last_read_at": None,
        "url": "https://git.example.test/team/app/actions/runs/12", "api_url": "", "comment_url": "",
        "private": 1, "source": "Gitea"},
        {"id": "gitea:n:13", "repo": "team/app", "type": "Issue", "title": "Issue update",
        "reason": "mention", "unread": 1, "updated_at": 1800000000.0, "last_read_at": None,
        "url": "https://git.example.test/team/app/issues/13", "api_url": "", "comment_url": "",
        "private": 1, "source": "Gitea"}]
    monkeypatch.setattr(adapter, "secret", lambda: "gitea-token")
    monkeypatch.setattr(adapter, "poll", lambda api, web, token: gitea_rows)
    conf = dict(core.DEFAULTS, gitea_api_url="https://api.example.test/api/v1", gitea_web_url="https://git.example.test")
    mirror = core.Mirror(tmp_path, fetch=fake_github([gh_note()]), conf=conf)
    try:
        mirror.poll(force=True)
        by_id = {item["id"]: item for item in mirror.threads("unread")}
        assert set(by_id) == {"1", "gitea:r:12", "gitea:n:13"}
        assert by_id["gitea:r:12"]["source"] == "Gitea"
        assert "green" in by_id["gitea:r:12"]["categories"]
        assert "issues" in by_id["1"]["categories"]
        marked = []
        def mark_read(api, ident, token):
            marked.append((api, ident, token))
            gitea_rows[1]["unread"] = 0
        monkeypatch.setattr(adapter, "mark_read", mark_read)
        assert mirror.act("gitea:n:13", "read")["ok"] and marked == [("https://api.example.test/api/v1", "13", "gitea-token")]
        assert mirror.act("gitea:r:12", "read")["ok"]
        mirror.poll(force=True)
        all_rows = {item["id"]: item for item in mirror.threads("all")}
        assert not all_rows["gitea:r:12"]["unread"]
        assert not all_rows["gitea:n:13"]["unread"]
    finally:
        mirror.close()


def test_gitea_rejects_unexpected_response_shapes():
    import pytest

    cases = [
        ({"error": "not a list"}, {"workflow_runs": []}, "notifications response"),
        ([], {"error": "not workflow runs"}, "Actions runs response"),
        ([None], {"workflow_runs": []}, "notification item"),
        ([], {"workflow_runs": [None]}, "Actions run item"),
    ]
    for notes, runs, message in cases:
        def fetch_json(url, token):
            return notes if "/notifications?" in url else runs

        with pytest.raises(adapter.GiteaError, match=message):
            adapter.poll("https://api.example.test/api/v1", "https://git.example.test", "secret", fetch_json)


def test_malformed_gitea_url_is_reported_as_source_error():
    import pytest

    with pytest.raises(adapter.GiteaError, match="valid Gitea API and web URLs"):
        adapter.poll("http://[", "https://git.example.test", "secret")


def test_gitea_rejects_plain_http_api_before_fetching():
    import pytest

    with pytest.raises(adapter.GiteaError, match="valid HTTPS Gitea API URL"):
        adapter.poll("http://internal/api/v1", "https://git.example.test", "secret",
                     lambda url, token: pytest.fail("insecure API URL was requested"))


def test_malformed_gitea_api_port_is_reported_as_source_error():
    import pytest

    with pytest.raises(adapter.GiteaError, match="valid Gitea API and web URLs"):
        adapter.poll("http://internal:abc/api/v1", "https://git.example.test", "secret")


def test_gitea_source_is_off_when_urls_are_not_configured(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "env_token", lambda: "github-token")
    monkeypatch.setattr(adapter, "secret", lambda: (_ for _ in ()).throw(AssertionError("secret read when disabled")))
    mirror = core.Mirror(tmp_path, fetch=fake_github(), conf=dict(core.DEFAULTS))
    try:
        mirror.poll(force=True)
        assert mirror.db.execute("SELECT COUNT(*) FROM thread WHERE source='Gitea'").fetchone()[0] == 0
        assert mirror.status()["error"] is None
    finally:
        mirror.close()


def test_missing_gitea_token_clears_stale_source_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "env_token", lambda: "github-token")
    monkeypatch.setattr(adapter, "secret", lambda: "gitea-token")
    monkeypatch.setattr(adapter, "poll", lambda *args: [{"id": "gitea:n:8", "repo": "team/app",
        "type": "Issue", "title": "Old item", "reason": "mention", "unread": 1,
        "updated_at": 1800000000.0, "last_read_at": None, "url": "https://git.example.test/team/app/issues/8",
        "api_url": "", "comment_url": "", "private": 1, "source": "Gitea"}])
    conf = dict(core.DEFAULTS, gitea_api_url="https://api.example.test/api/v1", gitea_web_url="https://git.example.test")
    mirror = core.Mirror(tmp_path, fetch=fake_github(), conf=conf)
    try:
        mirror.poll(force=True)
        assert mirror.db.execute("SELECT COUNT(*) FROM thread WHERE source='Gitea'").fetchone()[0] == 1
        mirror.gitea_token = ""
        mirror.poll(force=True)
        assert mirror.db.execute("SELECT COUNT(*) FROM thread WHERE source='Gitea'").fetchone()[0] == 0
    finally:
        mirror.close()


def test_gitea_notification_links_survive_a_url_prefix_deployment():
    note = {"id": 9, "unread": True, "reason": "mention", "updated_at": "2026-12-21T12:00:00Z",
        "repository": {"full_name": "team/app", "html_url": "http://internal/gitea/team/app"},
        "subject": {"type": "Issue", "title": "Bug", "url": "https://api.example.test/gitea/api/v1/repos/team/app/issues/12"}}
    rows = adapter.poll("https://api.example.test/gitea/api/v1", "https://git.example.test/gitea", "secret",
        lambda url, token: [note] if "/notifications?" in url else {"workflow_runs": []})
    assert rows[0]["url"] == "https://git.example.test/gitea/team/app/issues/12"


def test_gitea_action_run_links_survive_a_url_prefix_deployment():
    run = {"id": 99, "display_title": "CI", "status": "completed", "conclusion": "success",
        "updated_at": "2026-12-21T12:01:00Z", "html_url": "http://internal/gitea/team/app/actions/runs/99",
        "repository": {"full_name": "team/app", "private": True}}
    rows = adapter.poll("https://api.example.test/gitea/api/v1", "https://git.example.test/gitea", "secret",
        lambda url, token: [] if "/notifications?" in url else {"workflow_runs": [run]})
    assert rows[0]["url"] == "https://git.example.test/gitea/team/app/actions/runs/99"


def _gitea_mirror(tmp_path, monkeypatch, rows, login="gitea-user"):
    monkeypatch.setattr(core, "env_token", lambda: "github-token")
    monkeypatch.setattr(adapter, "secret", lambda: "gitea-token")
    monkeypatch.setattr(adapter, "poll", lambda api, web, token: [dict(r) for r in rows])
    monkeypatch.setattr(adapter, "login", lambda api, token: login)
    conf = dict(core.DEFAULTS, gitea_api_url="https://api.example.test/api/v1", gitea_web_url="https://git.example.test")
    return core.Mirror(tmp_path, fetch=fake_github([gh_note()]), conf=conf)


def _gitea_rows():
    base = {"repo": "team/app", "unread": 1, "updated_at": 1800000000.0, "last_read_at": None, "api_url": "",
            "comment_url": "", "private": 1, "source": "Gitea"}
    return [dict(base, id="gitea:r:12", type="WorkflowRun", title="CI passed", reason="success",
                 url="https://git.example.test/team/app/actions/runs/12"),
            dict(base, id="gitea:n:13", type="Issue", title="Issue update", reason="mention",
                 url="https://git.example.test/team/app/issues/13")]


def test_page_is_told_each_service_and_its_account(tmp_path, monkeypatch):
    mirror = _gitea_mirror(tmp_path, monkeypatch, _gitea_rows())
    try:
        mirror.poll(force=True)
        assert mirror.status()["sources"] == [
            {"service": "GitHub", "host": "github.com", "account": "user"},
            {"service": "Gitea", "host": "git.example.test", "account": "gitea-user"}]
    finally:
        mirror.close()


def test_only_github_is_listed_when_gitea_is_not_configured(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "env_token", lambda: "github-token")
    mirror = core.Mirror(tmp_path, fetch=fake_github([gh_note()]), conf=dict(core.DEFAULTS))
    try:
        mirror.poll(force=True)
        assert mirror.status()["sources"] == [{"service": "GitHub", "host": "github.com", "account": "user"}]
    finally:
        mirror.close()


def test_mark_all_read_includes_gitea_notifications_and_runs(tmp_path, monkeypatch):
    rows = _gitea_rows()
    mirror = _gitea_mirror(tmp_path, monkeypatch, rows)
    try:
        mirror.poll(force=True)
        assert mirror.counts()["unread"] == 3
        marked = []
        monkeypatch.setattr(adapter, "mark_read", lambda api, ident, token: marked.append(ident))
        out = mirror.read_all()
        assert out == {"ok": True, "message": "Marked 1 read on GitHub and 2 on Gitea."}
        assert marked == ["13"]  # the notification on Gitea; the Actions run is local only
        assert not [t for t in mirror.threads("unread") if t["source"] == "Gitea"]
        mirror.poll(force=True)  # Gitea still lists the run as it was: it stays read here
        assert not [t for t in mirror.threads("unread") if t["id"] == "gitea:r:12"]
    finally:
        mirror.close()


def test_mark_all_read_reports_a_gitea_failure_and_keeps_that_item_unread(tmp_path, monkeypatch):
    mirror = _gitea_mirror(tmp_path, monkeypatch, _gitea_rows())
    try:
        mirror.poll(force=True)
        def refuse(api, ident, token):
            raise adapter.GiteaError("Gitea request failed: HTTP 403")
        monkeypatch.setattr(adapter, "mark_read", refuse)
        out = mirror.read_all()
        assert not out["ok"] and "Gitea team/app: Gitea request failed: HTTP 403" in out["message"]
        assert [t["id"] for t in mirror.threads("unread") if t["source"] == "Gitea"] == ["gitea:n:13"]
    finally:
        mirror.close()


def test_done_removes_a_gitea_item_until_it_changes(tmp_path, monkeypatch):
    rows = _gitea_rows()
    mirror = _gitea_mirror(tmp_path, monkeypatch, rows)
    try:
        mirror.poll(force=True)
        marked = []
        monkeypatch.setattr(adapter, "mark_read", lambda api, ident, token: marked.append(ident))
        assert mirror.act("gitea:r:12", "done") == {"ok": True, "message": "Marked done in this inbox."}
        assert mirror.act("gitea:n:13", "done")["message"] == "Marked done in this inbox and read on Gitea."
        assert marked == ["13"]
        assert not mirror.act("gitea:n:13", "mute")["ok"] and not mirror.act("gitea:r:12", "done")["ok"]
        mirror.poll(force=True)  # Gitea lists both again, unchanged: they stay out
        assert [t["id"] for t in mirror.threads("all")] == ["1"]
        rows[0]["updated_at"] = 1800000500.0  # the run finished again
        mirror.poll(force=True)
        assert [t["id"] for t in mirror.threads("all") if t["source"] == "Gitea"] == ["gitea:r:12"]
        del rows[1]  # Gitea no longer lists the notification: its record goes too
        mirror.poll(force=True)
        assert [r["id"] for r in mirror.db.execute("SELECT id FROM dismissed")] == []
    finally:
        mirror.close()


def test_done_survives_gitea_restamping_the_notification_it_marked_read(tmp_path, monkeypatch):
    """Marking a notification read moves its ``updated_at`` on Gitea; only an unread one is news."""
    rows = _gitea_rows()
    note = next(r for r in rows if r["id"] == "gitea:n:13")
    mirror = _gitea_mirror(tmp_path, monkeypatch, rows)
    def shown():
        mirror.poll(force=True)
        return "gitea:n:13" in {t["id"] for t in mirror.threads("all")}
    try:
        assert shown()
        monkeypatch.setattr(adapter, "mark_read", lambda *_a: note.update(unread=0, updated_at=note["updated_at"] + 1340))
        before = dict(note)
        assert mirror.act("gitea:n:13", "done")["ok"]
        assert not shown() and not shown()
        after = dict(note)
        note.update(before)  # a poll that had asked Gitea just before Done was pressed
        assert not shown()
        note.update(after, unread=1, updated_at=after["updated_at"] + 60)  # someone commented
        assert shown()
        note.update(unread=0, updated_at=note["updated_at"] + 5)  # then read, not done: it stays listed
        assert shown()
    finally:
        mirror.close()


def test_gitea_login_reads_the_user_endpoint_over_https_only():
    seen = []
    def fetch_json(url, token):
        seen.append((url, token))
        return {"login": "andrew"}
    assert REAL_LOGIN("https://api.example.test/api/v1/", "secret", fetch_json) == "andrew"
    assert seen == [("https://api.example.test/api/v1/user", "secret")]
    assert REAL_LOGIN("http://api.example.test/api/v1", "secret", fetch_json) == "" and len(seen) == 1


def test_a_changed_token_looks_the_account_up_again(tmp_path, monkeypatch):
    mirror = _gitea_mirror(tmp_path, monkeypatch, _gitea_rows(), login="first")
    try:
        mirror.poll(force=True)
        assert mirror.status()["sources"][1]["account"] == "first"
        asked = []
        monkeypatch.setattr(adapter, "login", lambda api, token: asked.append(token) or "second")
        mirror.poll(force=True)  # same URL, same token: the cached account stands
        assert asked == [] and mirror.status()["sources"][1]["account"] == "first"
        mirror.gitea_token = "another-token"
        mirror.poll(force=True)
        assert asked == ["another-token"] and mirror.status()["sources"][1]["account"] == "second"
        def refuse(api, token):
            raise adapter.GiteaError("Gitea request failed: HTTP 401")
        monkeypatch.setattr(adapter, "login", refuse)
        mirror.gitea_token = "third-token"
        mirror.poll(force=True)  # unknown is shown rather than the previous token's account
        assert mirror.status()["sources"][1]["account"] is None
    finally:
        mirror.close()


def test_a_changed_github_token_looks_the_account_up_again(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "env_token", lambda: "github-token")
    logins = iter(["first", "second"])
    def fetch(method, url, headers, body):
        if url.endswith("/user"):
            return 200, {}, json.dumps({"login": next(logins)}).encode()
        return fake_github([gh_note()])(method, url, headers, body)
    mirror = core.Mirror(tmp_path, fetch=fetch, conf=dict(core.DEFAULTS))
    try:
        mirror.poll(force=True)
        mirror.poll(force=True)
        assert mirror.status()["login"] == "first"
        mirror.env_token = "replaced-token"
        mirror.poll(force=True)
        assert mirror.status()["login"] == "second"
    finally:
        mirror.close()


def test_a_failed_poll_after_a_token_change_does_not_keep_the_old_account(tmp_path, monkeypatch):
    mirror = _gitea_mirror(tmp_path, monkeypatch, _gitea_rows(), login="first")
    try:
        mirror.poll(force=True)
        assert mirror.status()["sources"][1]["account"] == "first"
        def refuse(api, web, token):
            raise adapter.GiteaError("Gitea request failed: HTTP 401")
        monkeypatch.setattr(adapter, "poll", refuse)
        mirror.gitea_token = "replaced-token"
        mirror.poll(force=True)
        assert mirror.status()["sources"][1]["account"] is None
        assert "401" in mirror.status()["error"]
    finally:
        mirror.close()
