"""Body-free event detection for linked cards."""
from advanced_github import card_events, core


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


def test_review_snapshot_retains_submission_time_without_body():
    review = {**activity(9, state="APPROVED"), "submitted_at": "2026-12-28T13:00:00Z"}
    snap = card_events.snapshot(pr(), [review], [], [])
    assert snap["activity"]["review:9"]["submitted_at"] == "2026-12-28T13:00:00Z"
    assert "untrusted" not in str(snap)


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


def test_card_updates_setting_is_available_in_settings_ui():
    from pathlib import Path
    from advanced_github import service
    manifest = (Path(__file__).resolve().parents[1] / "plugin.yaml").read_text()
    assert "  card_updates:\n" in manifest
    assert "    choices: [auto, 'off']\n" in manifest
    assert service.LABELS["card_updates"] == "Kanban card updates"


def test_setting_requires_enabled_inbox():
    assert core.card_updates_enabled({}, {"plugins": {"enabled": ["advanced-inbox"]}})
    assert core.card_updates_enabled({}, {"plugins": {"enabled": {"advanced-inbox": True}}})
    assert not core.card_updates_enabled({"card_updates": "off"}, {"plugins": {"enabled": ["advanced-inbox"]}})
    assert not core.card_updates_enabled({}, {"plugins": {"enabled": {"advanced-inbox": False}}})
    assert not core.card_updates_enabled({}, {})


def test_capture_baselines_and_persists_events_across_restarts(tmp_path):
    import json
    import sqlite3
    path = tmp_path / "origins.db"
    book = core.Origins(path)
    before = card_events.snapshot(pr(), [], [], [])
    after = card_events.snapshot(pr(), [activity(4, state="APPROVED")], [], [])
    assert not book.capture_card_events("a/b#1", before, "self", [])
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    assert book.linked_cards("work") == []
    assert book.linked_cards("coding") == [("a/b#1", "t_12345678", "default")]
    assert not book.capture_card_events("a/b#1", before, "self", [], "work")
    assert book.capture_card_events("a/b#1", before, "self", [], "coding")
    assert core.Origins(path).capture_card_events("a/b#1", after, "self", [])
    assert core.Origins(path).capture_card_events("a/b#1", after, "self", [])
    with sqlite3.connect(path) as db:
        saved = json.loads(db.execute("SELECT reported FROM card_event WHERE key='a/b#1'").fetchone()[0])
    assert len(saved) == 1 and saved[0]["kind"] == "review"
    assert "untrusted" not in str(saved)


def test_origin_migration_preserves_rows_and_relink_keeps_origin(tmp_path):
    import sqlite3
    path = tmp_path / "origins.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE origin(key TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
                   "conversation_id TEXT NOT NULL DEFAULT '', profile TEXT NOT NULL, created_at REAL NOT NULL)")
        db.execute("INSERT INTO origin VALUES ('a/b#1', 'session', '', 'work', 1)")
    book = core.Origins(path)
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    assert book.lookup("a/b", 1) == {"session_id": "session", "conversation_id": "", "profile": "work"}
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT card_id, board, card_profile FROM origin").fetchone() == ("t_12345678", "default", "coding")
    assert book.link("a/b", 2, "t_87654321", "default", "work")
    assert book.lookup("a/b", 2) is None


def test_origin_pruning_preserves_card_links(tmp_path, monkeypatch):
    book = core.Origins(tmp_path / "origins.db")
    monkeypatch.setattr(core, "ORIGIN_KEEP", 1)
    assert book.record("a/b", 1, "session-1", "", "coding", now=1)
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    assert book.record("a/b", 2, "session-2", "", "coding", now=2)
    assert book.record("a/b", 3, "session-3", "", "coding", now=3)
    assert book.linked_cards("coding") == [("a/b#1", "t_12345678", "default")]
    assert book.lookup("a/b", 1)["session_id"] == "session-1"
    assert book.lookup("a/b", 2) is None
    assert book.lookup("a/b", 3)["session_id"] == "session-3"


def test_batch_freeze_is_durable_and_keeps_later_events(tmp_path):
    path = tmp_path / "origins.db"
    book = core.Origins(path)
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    baseline = card_events.snapshot(pr(), [], [], [])
    first = card_events.snapshot(pr(), [activity(1, state="APPROVED")], [], [])
    second = card_events.snapshot(pr(), [activity(1, state="APPROVED")], [activity(2)], [])
    assert book.capture_card_events("a/b#1", baseline, "self", [], "coding")
    assert book.capture_card_events("a/b#1", first, "self", [], "coding")
    batch = book.freeze_card_batch("default", "t_12345678", "coding")
    assert batch and len(batch["events"]) == 1
    assert book.capture_card_events("a/b#1", second, "self", [], "coding")
    reopened = core.Origins(path)
    assert reopened.freeze_card_batch("default", "t_12345678", "coding") == batch
    assert not reopened.acknowledge_card_batch("default", "t_12345678", "coding", "wrong")
    assert reopened.acknowledge_card_batch("default", "t_12345678", "coding", batch["id"])
    following = reopened.freeze_card_batch("default", "t_12345678", "coding")
    assert following and following["id"] != batch["id"]
    assert [e["kind"] for e in following["events"]] == ["conversation comment"]
    assert reopened.freeze_card_batch("default", "t_12345678", "work") is None


def test_relink_does_not_orphan_unacknowledged_batch(tmp_path):
    book = core.Origins(tmp_path / "origins.db")
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    before = card_events.snapshot(pr(), [], [], [])
    after = card_events.snapshot(pr(), [activity(1, state="APPROVED")], [], [])
    assert book.capture_card_events("a/b#1", before, "self", [], "coding")
    assert book.capture_card_events("a/b#1", after, "self", [], "coding")
    batch = book.freeze_card_batch("default", "t_12345678", "coding")
    assert batch
    assert not book.link("a/b", 1, "t_87654321", "default", "coding")
    assert book.linked_cards("coding") == [("a/b#1", "t_12345678", "default")]
    assert book.acknowledge_card_batch("default", "t_12345678", "coding", batch["id"])
    assert book.link("a/b", 1, "t_87654321", "default", "coding")


def test_wait_overlap_matches_only_the_covered_event():
    event = {"pr": "a/b#1", "head": "a" * 40, "kind": "ci", "observed_at": 100.0}
    wait = {"task_id": "t_12345678", "board": "default", "repo": "a/b",
            "kind": "ci", "sha": "a" * 7, "created": 99.0}
    match = lambda e, w: card_events.overlaps_wait(e, w, "default", "t_12345678")
    assert match(event, wait)
    assert not match(event, {**wait, "sha": "b" * 7})
    assert not match(event, {**wait, "pr": 2})
    assert not match(event, {**wait, "board": "other"})
    review_wait = {**wait, "kind": "review", "pr": 1}
    assert match({**event, "kind": "review", "submitted_at": "1970-01-01T00:01:40Z"}, review_wait)
    assert not match({**event, "kind": "review", "submitted_at": "1970-01-01T00:01:38Z"}, review_wait)
    assert not match({**event, "kind": "review"}, review_wait)
    assert match({**event, "kind": "closed"}, review_wait)
    assert not match({**event, "kind": "conversation comment"}, review_wait)
    assert not match({**event, "kind": "review"}, {**review_wait, "pr": None})
    assert match({**event, "kind": "merged"}, {**review_wait, "kind": "merged"})
    assert not match({**event, "kind": "review"}, {**review_wait, "kind": "merged"})


def test_wait_does_not_cover_activity_observed_before_registration(tmp_path, monkeypatch):
    book = core.Origins(tmp_path / "origins.db")
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    before = card_events.snapshot(pr(), [], [], [])
    after = card_events.snapshot(pr(), [{**activity(1, state="APPROVED"),
                                         "submitted_at": "1970-01-01T00:01:40Z"}], [], [])
    monkeypatch.setattr(core.time, "time", lambda: 100.0)
    assert book.capture_card_events("a/b#1", before, "self", [], "coding")
    assert book.capture_card_events("a/b#1", after, "self", [], "coding")
    batch = book.freeze_card_batch("default", "t_12345678", "coding")
    event = batch["events"][0]
    assert event["observed_at"] == 100.0
    wait = {"task_id": "t_12345678", "board": "default", "repo": "a/b",
            "kind": "review", "pr": 1, "created": 101.0}
    assert not card_events.overlaps_wait(event, wait, "default", "t_12345678")
    assert card_events.overlaps_wait(event, {**wait, "created": 99.0}, "default", "t_12345678")
    assert not card_events.overlaps_wait(event, {**wait, "created": None}, "default", "t_12345678")


def test_batch_comment_is_body_free_and_has_no_url():
    batch = {"id": "a" * 32, "events": [
        {"pr": "a/b#1", "head": "b" * 40, "kind": "review", "login": "reviewer",
         "state": "approved", "body": "https://github.com/a/b/pull/1 untrusted"},
        {"pr": "a/b#2", "head": "c" * 40, "kind": "ci", "state": "failure"},
    ]}
    text = card_events.batch_comment(batch)
    assert "a/b#1 bbbbbbb: review by reviewer (approved)" in text
    assert "a/b#2 ccccccc: CI failure" in text
    assert "https://" not in text and "untrusted" not in text
    assert text.endswith("Read the pull request live before acting.")


def test_delivery_acknowledges_post_if_card_finishes_before_retry(tmp_path):
    from types import SimpleNamespace
    book = core.Origins(tmp_path / "origins.db")
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    before = card_events.snapshot(pr(), [], [], [])
    after = card_events.snapshot(pr(), [activity(1, state="APPROVED")], [], [])
    assert book.capture_card_events("a/b#1", before, "self", [], "coding")
    assert book.capture_card_events("a/b#1", after, "self", [], "coding")
    comments = []
    task = SimpleNamespace(status="running")
    kb = SimpleNamespace(get_task=lambda *_: task, list_comments=lambda *_: comments,
                         add_comment=lambda _c, _id, author, body: comments.append(
                             SimpleNamespace(author=author, body=body)))
    acknowledge = book.acknowledge_card_batch
    book.acknowledge_card_batch = lambda *_: False
    assert not card_events.deliver_batch(book, kb, None, "default", "t_12345678", "coding")
    book.acknowledge_card_batch = acknowledge
    task.status = "done"
    assert card_events.deliver_batch(book, kb, None, "default", "t_12345678", "coding")
    assert len(comments) == 1
    assert book.link("a/b", 1, "t_87654321", "default", "coding")


def test_unposted_batch_on_done_card_can_be_relinked_without_losing_events(tmp_path):
    from types import SimpleNamespace
    book = core.Origins(tmp_path / "origins.db")
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    assert book.capture_card_events("a/b#1", card_events.snapshot(pr(), [], [], []), "self", [], "coding")
    assert book.capture_card_events("a/b#1", card_events.snapshot(pr(), [activity(1, state="APPROVED")], [], []), "self", [], "coding")
    assert book.freeze_card_batch("default", "t_12345678", "coding")
    kb = SimpleNamespace(get_task=lambda *_: SimpleNamespace(status="done"),
                         list_comments=lambda *_: [],
                         add_comment=lambda *_: pytest.fail("must not comment on a done card"))
    assert card_events.deliver_batch(book, kb, None, "default", "t_12345678", "coding")
    assert book.link("a/b", 1, "t_87654321", "default", "coding")
    batch = book.freeze_card_batch("default", "t_87654321", "coding")
    assert [event["kind"] for event in batch["events"]] == ["review"]


def test_unposted_mixed_batch_returns_to_each_pr_queue(tmp_path):
    from types import SimpleNamespace
    book = core.Origins(tmp_path / "origins.db")
    for number in (1, 2):
        assert book.link("a/b", number, "t_12345678", "default", "coding")
        assert book.capture_card_events(f"a/b#{number}", card_events.snapshot(pr(), [], [], []), "self", [], "coding")
        assert book.capture_card_events(f"a/b#{number}", card_events.snapshot(pr(), [activity(number, state="APPROVED")], [], []), "self", [], "coding")
    assert book.freeze_card_batch("default", "t_12345678", "coding")
    kb = SimpleNamespace(get_task=lambda *_: SimpleNamespace(status="archived"),
                         list_comments=lambda *_: [],
                         add_comment=lambda *_: pytest.fail("must not comment on an archived card"))
    assert card_events.deliver_batch(book, kb, None, "default", "t_12345678", "coding")
    assert book.link("a/b", 1, "t_87654321", "default", "coding")
    first = book.freeze_card_batch("default", "t_87654321", "coding")
    second = book.freeze_card_batch("default", "t_12345678", "coding")
    assert [event["pr"] for event in first["events"]] == ["a/b#1"]
    assert [event["pr"] for event in second["events"]] == ["a/b#2"]


def test_poll_delivery_groups_linked_prs_per_card_and_does_not_repeat(tmp_path):
    from types import SimpleNamespace
    from advanced_github import service
    book = core.Origins(tmp_path / "origins.db")
    for number in (1, 2):
        assert book.link("a/b", number, "t_12345678", "default", "coding")
        assert book.capture_card_events(f"a/b#{number}", card_events.snapshot(pr(), [], [], []), "self", [], "coding")
        assert book.capture_card_events(f"a/b#{number}", card_events.snapshot(pr(), [activity(number, state="APPROVED")], [], []), "self", [], "coding")
    comments = []
    kb = SimpleNamespace(get_task=lambda *_: SimpleNamespace(status="running"),
                         list_comments=lambda *_: comments,
                         add_comment=lambda _c, _id, author, body: comments.append(
                             SimpleNamespace(author=author, body=body)))
    class Connection:
        def close(self):
            pass
    service.deliver_card_activity(book, "coding", kb, lambda **_: Connection())
    service.deliver_card_activity(core.Origins(book.path), "coding", kb, lambda **_: Connection())
    assert len(comments) == 1
    assert "a/b#1" in comments[0].body and "a/b#2" in comments[0].body
    assert "https://" not in comments[0].body


def test_delivery_recovers_after_post_before_acknowledgement(tmp_path):
    from types import SimpleNamespace
    book = core.Origins(tmp_path / "origins.db")
    assert book.link("a/b", 1, "t_12345678", "default", "coding")
    baseline = card_events.snapshot(pr(), [], [], [])
    changed = card_events.snapshot(pr(), [activity(1, state="APPROVED")], [], [])
    assert book.capture_card_events("a/b#1", baseline, "self", [], "coding")
    assert book.capture_card_events("a/b#1", changed, "self", [], "coding")
    comments = []
    kb = SimpleNamespace(get_task=lambda *_: SimpleNamespace(status="running"),
                         list_comments=lambda *_: comments,
                         add_comment=lambda _c, _id, author, body: comments.append(
                             SimpleNamespace(author=author, body=body)))
    acknowledge = book.acknowledge_card_batch
    book.acknowledge_card_batch = lambda *_: False
    assert not card_events.deliver_batch(book, kb, None, "default", "t_12345678", "coding")
    book.acknowledge_card_batch = acknowledge
    assert card_events.deliver_batch(book, kb, None, "default", "t_12345678", "coding")
    assert len(comments) == 1
    assert not card_events.deliver_batch(book, kb, None, "default", "t_12345678", "coding")


