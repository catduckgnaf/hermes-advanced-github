import json

import pytest

from advanced_github import core


def node():
    return {"number": 1, "repository": {"nameWithOwner": "o/r"},
            "comments": {"nodes": []}, "reviews": {"nodes": []},
            "reviewThreads": {"nodes": []}}


def test_snapshot_includes_nonempty_and_empty_reviews_and_inline_comments():
    n = node()
    n["reviews"]["nodes"] = [{"submittedAt": "2026-01-01T00:00:00Z", "author": {"login": "Alice"}, "body": ""}]
    n["reviewThreads"]["nodes"] = [{"comments": {"nodes": [{"createdAt": "2026-01-02T00:00:00Z", "author": {"login": "Bob"}, "body": "hello"}]}}]
    snapshot = json.loads(core.pr_row(n)["unhide_snapshot"])
    assert snapshot["activity"]["alice"] == "2026-01-01T00:00:00Z"
    assert snapshot["activity"]["bob"] == "2026-01-02T00:00:00Z"


def test_unhide_comparison_detects_other_activity_but_not_self():
    old = {"activity": {"alice": "2026-01-01T00:00:00Z"}, "review": "", "ci": "pending", "review_requested": False}
    current = {**old, "activity": {**old["activity"], "me": "2026-01-02T00:00:00Z"}}
    assert not core.pr_unhide_reasons(old, current, "me")
    current["activity"]["alice"] = "2026-01-03T00:00:00Z"
    assert "activity" in core.pr_unhide_reasons(old, current, "me")


def test_unhide_comparison_handles_transitions_and_missing_baseline():
    old = {"activity": {}, "review": "", "ci": "pending", "review_requested": False}
    current = {**old, "ci": "failure", "review_requested": True}
    assert set(core.pr_unhide_reasons(old, current, "me")) == {"ci_failure", "review_requested"}
    assert not core.pr_unhide_reasons(None, current, "me")
    assert not core.pr_unhide_reasons(current, {**current, "ci": "success"}, "me")


def test_review_decision_change_unhides_without_a_new_review():
    old = {"activity": {}, "review": "approved", "ci": "success", "review_requested": False}
    current = {**old, "review": "changes_requested"}
    assert "review_decision" in core.pr_unhide_reasons(old, current, "me")


@pytest.mark.parametrize("login", ["", None])
def test_review_decision_and_ci_changes_do_not_require_a_known_login(login):
    old = {"activity": {}, "review": "approved", "ci": "success", "review_requested": False}
    current = {**old, "review": "changes_requested", "ci": "failure"}
    assert set(core.pr_unhide_reasons(old, current, login)) == {"review_decision", "ci_failure"}
