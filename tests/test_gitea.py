"""Optional Gitea source normalization and mirror integration."""
import json
import sys

core = sys.modules["advanced_github"].core
adapter = core.gitea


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
