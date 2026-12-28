"""Body-free event detection for linked cards."""
from advanced_github import card_events


def pr(state="open", merged_at=None, head="a" * 40):
    return {"state": state, "merged_at": merged_at, "head": {"sha": head}}


def activity(identity, login="other", state=None):
    return {"id": identity, "user": {"login": login}, "state": state, "body": "untrusted"}


def test_first_look_is_a_silent_baseline():
    now = card_events.snapshot(pr(), [activity(1, state="APPROVED")], [], [])
    now["ci"] = "success"
    assert card_events.changes(None, now, "self", []) == []
    assert "untrusted" not in str(now)


def test_detects_ci_review_comments_and_merge_without_repeating():
    old = card_events.snapshot(pr(), [], [], [])
    old["ci"] = "pending"
    now = card_events.snapshot(pr("closed", "2026-01-01"), [activity(1, state="APPROVED")],
                               [activity(2)], [activity(3)])
    now["ci"] = "failure"
    events = card_events.changes(old, now, "self", [])
    assert [item["kind"] for item in events] == ["ci", "merged", "review", "conversation comment", "inline comment"]
    assert events[2]["state"] == "approved"
    assert card_events.changes(now, now, "self", []) == []
    later = {**now, "ci": "success"}
    assert card_events.changes(now, later, "self", [])[0]["state"] == "success"


def test_closed_and_new_head_ci():
    before = card_events.snapshot(pr(), [], [], [])
    before["ci"] = "success"
    after = card_events.snapshot(pr("closed", head="b" * 40), [], [], [])
    after["ci"] = "success"
    assert [event["kind"] for event in card_events.changes(before, after, "self", [])] == ["ci", "closed"]


def test_own_login_skipped_but_configured_reviewer_counts():
    before = card_events.snapshot(pr(), [], [], [])
    after = card_events.snapshot(pr(), [activity(1, "self", "COMMENTED")],
                                 [activity(2, "self")], [activity(3, "self")])
    assert card_events.changes(before, after, "self", []) == []
    events = card_events.changes(before, after, "self", ["Self"])
    assert len(events) == 1 and events[0]["kind"] == "review"
