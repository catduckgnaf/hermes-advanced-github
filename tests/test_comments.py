"""Comment previews and on-demand comment reads."""
import json

import pytest

from tests.test_github import core, gh, note, pr_node, service


def test_pr_preview_orders_comment_kinds_and_skips_empty_reviews():
    node = pr_node("sample/app", 7, "Invented request")
    node["comments"] = {"nodes": [{"body": "Conversation note", "createdAt": "2026-12-20T09:00:00Z",
        "author": {"login": "reviewer-a"}, "url": "https://github.com/sample/app/pull/7#issuecomment-3"}]}
    node["reviews"] = {"nodes": [
        {"body": "Earlier non-empty review summary", "submittedAt": "2026-12-20T10:30:00Z",
         "author": {"login": "reviewer-d"}, "url": "https://github.com/sample/app/pull/7#pullrequestreview-4"},
        {"body": "", "submittedAt": "2026-12-20T11:00:00Z", "author": {"login": "reviewer-b"},
         "url": "https://github.com/sample/app/pull/7#pullrequestreview-5"},
    ]}
    # This thread belongs to an earlier review, but its comment is newer than the
    # latest review summary and must still be eligible for the preview.
    node["reviewThreads"] = {"nodes": [{"comments": {"nodes": [
        {"body": "Inline note", "path": "src/sample.py", "createdAt": "2026-12-20T12:00:00Z",
         "author": {"login": "reviewer-c"}, "url": "https://github.com/sample/app/pull/7#discussion_r4"}]}}]}
    result = core.pr_row(node)
    comments = json.loads(result["comments"])
    assert [comment["kind"] for comment in comments] == ["inline", "review", "conversation"]
    assert comments[0]["path"] == "src/sample.py"
    assert comments[0]["author"] == "reviewer-c"
    assert comments[1]["body"] == "Earlier non-empty review summary"
    assert "reviewThreads(first: 10)" in core.PR_FIELDS
    assert "reviewThreads(first: 100)" not in core.PR_FIELDS
    assert "reviews(last: 10)" in core.PR_FIELDS


def test_pr_preview_paginates_past_100_threads_for_recent_reply():
    node = pr_node("sample/app", 7, "Invented request")
    node["comments"] = {"nodes": []}
    node["reviews"] = {"nodes": []}
    node["reviewThreads"] = {
        "nodes": [{"comments": {"nodes": [{"body": f"Older note {i}", "path": "src/old.py",
            "createdAt": "2026-12-19T10:00:00Z", "author": {"login": "reviewer-a"},
            "url": "https://github.com/sample/app/pull/7#discussion_r1"}]}} for i in range(100)],
        "pageInfo": {"hasNextPage": True, "endCursor": "thread-cursor-100"},
    }
    cursors = []

    def fetch_page(cursor):
        cursors.append(cursor)
        return {"nodes": [{"comments": {"nodes": [{"body": "Recent reply on older thread", "path": "src/old.py",
            "createdAt": "2026-12-21T12:00:00Z", "author": {"login": "reviewer-b"},
            "url": "https://github.com/sample/app/pull/7#discussion_r2"}]}}],
            "pageInfo": {"hasNextPage": False, "endCursor": None}}

    complete = core.complete_review_threads(node, fetch_page)
    comments = json.loads(core.pr_row(complete)["comments"])
    assert cursors == ["thread-cursor-100"]
    assert comments[0]["body"] == "Recent reply on older thread"


def test_pr_comment_cache_is_refreshed_when_its_validity_marker_is_missing(gh, monkeypatch):
    _, mirror, _ = gh
    node = pr_node("sample/app", 7, "Invented request")
    node["comments"] = {"nodes": [{"body": "Fresh cached comment", "createdAt": "2026-12-20T12:00:00Z",
        "author": {"login": "reviewer-a"}, "url": "https://github.com/sample/app/pull/7#issuecomment-3"}]}
    stale = core.pr_row(node)
    stale["comments"] = "[]"
    stale["comments_updated_at"] = 0
    mirror._replace("pr", [stale])
    calls = []

    def graphql(query, variables):
        calls.append(query)
        return {"mine": {"nodes": [node]}}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(1)
    cached = mirror.pr_row("sample/app", 7)
    assert json.loads(cached["comments"])[0]["body"] == "Fresh cached comment"
    assert cached["comments_updated_at"] == cached["updated_at"]
    assert len(calls) == 1

    def unchanged_graphql(query, variables):
        calls.append(query)
        node_without_comment_data = {**node, "comments": {"nodes": []}}
        return {"mine": {"nodes": [node_without_comment_data]}}

    monkeypatch.setattr(mirror, "_graphql", unchanged_graphql)
    mirror._poll_prs(2)
    cached = mirror.pr_row("sample/app", 7)
    assert json.loads(cached["comments"])[0]["body"] == "Fresh cached comment"
    assert len(calls) == 2


def test_unchanged_preview_marker_does_not_mask_new_review_activity(gh, monkeypatch):
    _, mirror, _ = gh
    mirror.set_meta(login="owner")
    node = pr_node("sample/app", 7, "Invented request")
    old = core.pr_row(node)
    old["unhide_snapshot"] = json.dumps({"activity": {"earlier": "2026-01-01T00:00:00Z"}})
    mirror._replace("pr", [old])
    mirror.set_pr_visibility(["sample/app#7"], True)
    node["activityReviews"] = {"nodes": [{"submittedAt": "2026-12-21T12:00:00Z",
                                          "author": {"login": "reviewer"}}]}
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"mine": {"nodes": [node]}})
    mirror._poll_prs(1)
    assert "sample/app#7" not in mirror.hidden_pr_keys()
    activity = json.loads(mirror.pr_row("sample/app", 7)["unhide_snapshot"])["activity"]
    assert set(activity) >= {"earlier", "reviewer"}


def test_inflight_poll_does_not_unhide_a_newer_hide_snapshot(gh, monkeypatch):
    _, mirror, _ = gh
    node = pr_node("sample/app", 7, "Invented request")
    node["reviewDecision"] = "REVIEW_REQUIRED"
    old = core.pr_row(node)
    mirror._replace("pr", [old])

    def graphql(query, variables):
        # Another mirror writes newer state and the user hides it while this
        # older request is in flight. Its response must not undo that hide.
        mirror.db.execute("UPDATE pr SET review='approved' WHERE key='sample/app#7'")
        mirror.set_pr_visibility(["sample/app#7"], True)
        return {"mine": {"nodes": [node]}}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(1)
    assert "sample/app#7" in mirror.hidden_pr_keys()
    assert mirror.pr_row("sample/app", 7)["review"] == "approved"

    # A later poll still observes a real subsequent decision change.
    node["reviewDecision"] = "CHANGES_REQUESTED"
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"mine": {"nodes": [node]}})
    mirror._poll_prs(2)
    assert "sample/app#7" not in mirror.hidden_pr_keys()


def test_inflight_poll_does_not_undo_unhide_and_rehide_with_same_snapshot(gh, monkeypatch):
    _, mirror, _ = gh
    node = pr_node("sample/app", 7, "Invented request")
    node["reviewDecision"] = "APPROVED"
    mirror._replace("pr", [core.pr_row(node)])
    mirror.set_pr_visibility(["sample/app#7"], True)
    node["reviewDecision"] = "CHANGES_REQUESTED"

    def graphql(query, variables):
        # A user changes their mind while an older poll is in flight. The
        # second hide has identical signals, but is a distinct user action.
        mirror.set_pr_visibility(["sample/app#7"], False)
        mirror.set_pr_visibility(["sample/app#7"], True)
        return {"mine": {"nodes": [node]}}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(1)
    assert "sample/app#7" in mirror.hidden_pr_keys()
    assert mirror.pr_row("sample/app", 7)["review"] == "approved"


def test_hidden_pr_outside_search_window_is_polled_for_attention(gh, monkeypatch):
    _, mirror, _ = gh
    mirror.set_meta(login="owner")
    node = pr_node("sample/app", 7, "Invented request")
    old = core.pr_row(node)
    old["mine"] = 1
    mirror._replace("pr", [old])
    mirror.set_pr_visibility(["sample/app#7"], True)
    node["activityReviews"] = {"nodes": [{"submittedAt": "2026-12-21T12:00:00Z",
                                          "author": {"login": "reviewer"}}]}
    calls = []

    def graphql(query, variables):
        calls.append(variables)
        return {"t0": {"pullRequest": node}} if variables.get("o0") == "sample" else {}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(1)
    assert any(call.get("o0") == "sample" and call.get("p0") == 7 for call in calls)
    assert "sample/app#7" not in mirror.hidden_pr_keys()
    assert mirror.pr_row("sample/app", 7)["mine"] == 1


@pytest.mark.parametrize("state", ["CLOSED", "MERGED"])
def test_hidden_pr_cleanup_when_closed_outside_search_window(gh, monkeypatch, state):
    _, mirror, _ = gh
    node = pr_node("sample/app", 7, "Invented request")
    mirror._replace("pr", [core.pr_row(node)])
    mirror.set_pr_visibility(["sample/app#7"], True)
    node["state"] = state
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"t0": {"pullRequest": node}})
    mirror._poll_prs(1)
    assert "sample/app#7" not in mirror.hidden_pr_keys()


def test_older_overlapping_poll_cannot_replace_newer_poll(gh, monkeypatch):
    _, mirror, _ = gh
    old = pr_node("sample/app", 7, "Invented request")
    old["reviewDecision"] = "REVIEW_REQUIRED"
    newer = pr_node("sample/app", 7, "Invented request")
    newer["reviewDecision"] = "APPROVED"
    def newer_result(query, variables):
        return {"mine": {"nodes": [newer]}}
    def older_result(query, variables):
        monkeypatch.setattr(mirror, "_graphql", newer_result)
        mirror._poll_prs(2)
        return {"mine": {"nodes": [old]}}
    monkeypatch.setattr(mirror, "_graphql", older_result)
    mirror._poll_prs(1)
    assert mirror.pr_row("sample/app", 7)["review"] == "approved"


def test_hidden_pr_survives_inaccessible_poll_and_recovers(gh, monkeypatch):
    _, mirror, _ = gh
    mirror.set_meta(login="owner")
    node = pr_node("sample/app", 7, "Invented request")
    old = core.pr_row(node)
    old["mine"] = 1
    mirror._replace("pr", [old])
    mirror.set_pr_visibility(["sample/app#7"], True)
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"t0": None})
    mirror._poll_prs(1)
    assert mirror.pr_row("sample/app", 7)["mine"] == 1
    assert "sample/app#7" in mirror.hidden_pr_keys()
    node["reviewDecision"] = "CHANGES_REQUESTED"
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"t0": {"pullRequest": node}})
    mirror._poll_prs(2)
    assert "sample/app#7" not in mirror.hidden_pr_keys()


def test_hidden_pr_outside_search_window_unhides_on_review_request(gh, monkeypatch):
    _, mirror, _ = gh
    mirror.set_meta(login="owner")
    node = pr_node("sample/app", 7, "Invented request")
    mirror._replace("pr", [core.pr_row(node)])
    mirror.set_pr_visibility(["sample/app#7"], True)
    node["reviewRequests"] = {"nodes": [{"requestedReviewer": {"login": "owner"}}]}
    queries = []

    def graphql(query, variables):
        queries.append(query)
        return {"t0": {"pullRequest": node}}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(1)
    assert "reviewRequests" in queries[0]
    assert "sample/app#7" not in mirror.hidden_pr_keys()


def test_expanded_comments_are_read_on_demand_and_ordered(gh, monkeypatch):
    _, mirror, _ = gh
    row = core.pr_row(pr_node("sample/app", 7, "Invented request"))
    mirror._replace("pr", [row])
    calls = []
    def get(method, endpoint, **kwargs):
        calls.append(endpoint)
        kind = "conversation" if "/issues/" in endpoint else "review" if "/reviews?" in endpoint else "inline"
        date = {"conversation": "2026-12-20T09:00:00Z", "review": "2026-12-20T11:00:00Z", "inline": "2026-12-20T10:00:00Z"}[kind]
        body = "Review summary" if kind == "review" else "Invented comment"
        return 200, {}, [{"body": body, "created_at": date, "submitted_at": date, "user": {"login": "reviewer-a"},
                          "path": "src/sample.py" if kind == "inline" else "", "html_url": "https://github.com/sample/app/pull/7"}]
    monkeypatch.setattr(mirror, "_call", get)
    result = mirror.comment_details("sample/app", 7)
    assert [comment["kind"] for comment in result] == ["review", "inline", "conversation"]
    assert calls == ["/repos/sample/app/issues/7/comments?per_page=100&page=1",
                     "/repos/sample/app/pulls/7/reviews?per_page=100&page=1",
                     "/repos/sample/app/pulls/7/comments?per_page=100&page=1"]


def test_expanded_comments_read_latest_page_when_paginated(gh, monkeypatch):
    _, mirror, _ = gh
    mirror._replace("pr", [core.pr_row(pr_node("sample/app", 7, "Invented request"))])
    calls = []

    def get(method, endpoint, **kwargs):
        calls.append(endpoint)
        if endpoint.endswith("page=1"):
            return 200, {"Link": '<https://api.github.com/repos/sample/app/comments?per_page=100&page=3>; rel="last"'}, []
        return 200, {}, [{"body": "Newest invented comment", "created_at": "2026-12-20T12:00:00Z",
                          "user": {"login": "reviewer-a"}, "html_url": "https://github.com/sample/app/pull/7"}]

    monkeypatch.setattr(mirror, "_call", get)
    comments = mirror.comment_details("sample/app", 7)
    assert comments[0]["body"] == "Newest invented comment"
    assert [endpoint.rsplit("page=", 1)[-1] for endpoint in calls] == ["1", "3", "2"] * 3
    assert [endpoint.split("?", 1)[0] for endpoint in calls] == [
        *["/repos/sample/app/issues/7/comments"] * 3,
        *["/repos/sample/app/pulls/7/reviews"] * 3,
        *["/repos/sample/app/pulls/7/comments"] * 3,
    ]
    assert all("?per_page=100&page=" in endpoint for endpoint in calls)


def test_expanded_reviews_step_back_past_empty_pages_and_stop_when_full(gh, monkeypatch):
    _, mirror, _ = gh
    mirror._replace("pr", [core.pr_row(pr_node("sample/app", 7, "Invented request"))])
    calls = []

    def review(body, minute):
        return {"body": body, "submitted_at": f"2026-12-20T12:{minute:02d}:00Z", "user": {"login": "reviewer-a"},
                "html_url": "https://github.com/sample/app/pull/7"}

    def get(method, endpoint, **kwargs):
        if "/reviews?" not in endpoint:
            return 200, {}, []
        page = int(endpoint.rsplit("page=", 1)[-1])
        calls.append(page)
        link = '<https://api.github.com/repos/sample/app/pulls/7/reviews?per_page=100&page=4>; rel="last"'
        pages = {1: [review("Too old", 1)], 2: [review("Not needed", 2)],
                 3: [review(f"Summary {i}", 10 + i) for i in range(6)], 4: [review("", 50), review("  ", 51)]}
        return 200, {"Link": link}, pages[page]

    monkeypatch.setattr(mirror, "_call", get)
    comments = mirror.comment_details("sample/app", 7)
    assert [comment["body"] for comment in comments] == [f"Summary {i}" for i in (5, 4, 3, 2, 1)]
    assert calls == [1, 4, 3]


def test_unknown_thread_is_rejected_without_a_github_request(gh):
    _, mirror, _ = gh
    with pytest.raises(core.GitHubError, match="Unknown"):
        mirror.comment_details("sample/app", 7, thread_id="not-in-store")


def test_issue_thread_must_match_known_notification_and_does_not_mark_read(gh, monkeypatch):
    _, mirror, _ = gh
    mirror._replace_source("GitHub", [core.thread_row(note(12, "sample/app", "Issue", "Invented issue"))])
    calls = []
    def get(method, endpoint, **kwargs):
        calls.append((method, endpoint))
        return 200, {}, []
    monkeypatch.setattr(mirror, "_call", get)
    assert mirror.comment_details("sample/app", 1, thread_id="12") == []
    assert calls == [("GET", "/repos/sample/app/issues/1/comments?per_page=100&page=1")]
    assert mirror.db.execute("SELECT unread FROM thread WHERE id='12'").fetchone()[0] == 1


def test_comment_api_errors_are_returned_without_read_side_effects(gh, monkeypatch):
    _, mirror, _ = gh
    mirror._replace("pr", [core.pr_row(pr_node("sample/app", 7, "Invented request"))])
    def fail(*args, **kwargs):
        raise core.GitHubError("GitHub rate limit exceeded")
    monkeypatch.setattr(mirror, "_call", fail)
    result = service.comments("sample/app", 7, mirror=mirror)
    assert result == {"ok": False, "message": "GitHub rate limit exceeded"}


def test_gitea_subject_url_is_not_accepted_as_a_github_comment_thread():
    assert core.comment_key_of("https://gitea.example.test/api/v1/repos/sample/app/issues/7") == ""


def test_issue_preview_query_names_the_repository_and_is_cached(gh, monkeypatch):
    _, mirror, _ = gh
    mirror._replace_source("GitHub", [core.thread_row(note(12, "sample/app", "Issue", "Invented issue"))])
    calls = []

    def graphql(query, variables):
        if "issue(number" not in query:
            return {}
        calls.append((query, variables))
        return {"i0": {"issue": {"comments": {"nodes": [{"body": "y" * 5000, "createdAt": "2026-12-20T12:00:00Z",
            "author": {"login": "reviewer-a"}, "url": "https://github.com/sample/app/issues/1#issuecomment-1"}]}}}}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(1)
    mirror._poll_prs(2)
    assert len(calls) == 1
    query, variables = calls[0]
    assert "$io0: String!, $in0: String!, $ip0: Int!" in query and "repository(owner: $io0, name: $in0)" in query
    assert variables == {"io0": "sample", "in0": "app", "ip0": 1}
    preview = mirror.threads("all")[0]["comment_preview"][0]
    assert preview["author"] == "reviewer-a" and len(preview["body"]) == core.PREVIEW_BODY_CHARS


def test_failed_preview_lookups_never_block_the_pull_request_refresh(gh, monkeypatch):
    _, mirror, _ = gh
    mirror._replace_source("GitHub", [core.thread_row(note(12, "sample/app", "Issue", "Invented issue"))])
    node = pr_node("sample/app", 7, "Invented request")
    node["reviewThreads"] = {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": "next"}}

    def graphql(query, variables):
        if "issue(number" in query or "$after" in query:
            raise core.GitHubError("simulated failure")
        return {"mine": {"nodes": [node]}}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(5)
    row = mirror.pr_row("sample/app", 7)
    assert row["title"] == "Invented request" and row["comments_updated_at"] == 0  # retried next refresh
    marker = mirror.db.execute("SELECT comment_preview_updated_at FROM thread WHERE id='12'").fetchone()[0]
    assert marker is None
