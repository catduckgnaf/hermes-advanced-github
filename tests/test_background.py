"""Review and Work on comments run in the background (issue #9): the run record (one run per action, pull request and
head), planning without a double-click claim, and the real ``desktop/plugin.js`` under node with a stubbed SDK and a
scripted gateway (skipped when node is not installed). Nothing here talks to GitHub or to a real gateway."""
import importlib.util
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

core = sys.modules["advanced_github"].core
service = sys.modules["advanced_github"].service
runbook = sys.modules["advanced_github"].runs
ledger = sys.modules["advanced_github"].ledger
ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "desktop" / "plugin.js").read_text()
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

_spec = importlib.util.spec_from_file_location("advanced_github_fakes_bg", Path(__file__).with_name("test_github.py"))
_fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fakes)
FakeGitHub, pr_node = _fakes.FakeGitHub, _fakes.pr_node

A, B = "a" * 40, "b" * 40
CONF = {**core.DEFAULTS, "review_account": "duckcatgnaf"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    fake = FakeGitHub()
    m = core.Mirror(tmp_path, fetch=fake, clock=lambda: 1_800_000_000.0, conf=dict(CONF))
    fake.mine = [pr_node("catduck/app", 7, "Mine", author="catduck")]
    fake.owned = [pr_node("catduck/app", 9, "Theirs", author="someone")]
    fake.review = [pr_node("up/stream", 3, "Asked of me", author="other")]
    m.poll()
    yield fake, m, core.Origins(tmp_path / "origins.db"), runbook.Runs(tmp_path / "runs.db")
    m.close()


def start(env, action, repo="catduck/app", number=7, **kw):
    fake, m, book, runs = env
    return service.run_start(action, repo, number, mirror=m, origins=book, runs=runs, **kw)


# --------------------------------------------------------------------------- the run record

def test_one_run_per_action_pull_request_and_head(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    how, first = runs.start("review", "o/r", 1, A, "duckcatgnaf", now=100)
    assert how == "started" and first["state"] == "queued"
    for _ in range(3):  # a double click, a second window, a reload
        how, again = runs.start("review", "o/r", 1, A, "duckcatgnaf", now=101)
        assert how == "active" and again["id"] == first["id"]
    assert runbook.Runs(tmp_path / "r.db").start("review", "o/r", 1, A, now=102)[0] == "active"  # a restart
    assert runs.start("work", "o/r", 1, A, now=100)[0] == "started"   # the other action is its own run
    assert runs.start("review", "o/r", 2, A, now=100)[0] == "started"  # another pull request
    how, fresh = runs.start("review", "o/r", 1, B, now=103)            # a new head is a fresh run
    assert how == "started" and fresh["id"] != first["id"]


def test_a_finished_run_for_an_older_head_is_never_reused(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, old = runs.start("review", "o/r", 1, A, now=1)
    runs.report(old["id"], "completed", "Finished.", now=2)
    assert runs.start("review", "o/r", 1, A, now=3)[0] == "done"
    how, new = runs.start("review", "o/r", 1, B, now=3)
    assert how == "started" and new["head"] == B


def test_retry_only_after_the_earlier_run_is_over(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("work", "o/r", 1, A, now=1)
    assert runs.start("work", "o/r", 1, A, retry=True, now=2)[0] == "active"  # not terminal: no second run
    runs.report(run["id"], "failed", "The gateway refused.", now=3)
    assert runs.start("work", "o/r", 1, A, now=4)[0] == "retry"                # explicit only
    how, again = runs.start("work", "o/r", 1, A, retry=True, now=5)
    assert how == "started" and again["attempt"] == 2 and again["id"] != run["id"]
    assert again["request_id"] != run["request_id"] and again["submission_id"] != run["submission_id"]


def test_state_only_moves_forward_and_a_finished_run_never_changes(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 1, A, now=1)
    assert runs.report(run["id"], "running", "Running.", now=2)["state"] == "running"
    assert runs.report(run["id"], "queued", now=3)["state"] == "running"       # never back to queued
    assert runs.report(run["id"], "completed", "Finished.", now=4)["state"] == "completed"
    after = runs.report(run["id"], "failed", "late", now=5)                     # the first terminal answer wins
    assert after["state"] == "completed" and after["detail"] == "Finished."
    assert runs.report("nope", "failed") is None


def test_a_cancel_after_the_claim_for_sending_only_asks_and_the_gateway_settles_it(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 2, A, now=1)
    claimed = runs.report(run["id"], detail="Sending.", sending=True, now=2)
    assert claimed["state"] == "queued" and "sending" not in runbook.public(claimed)
    row = runs.cancel(run["id"], now=3)                       # between the claim and the gateway's admission
    assert row["state"] == "queued" and row["cancel_requested"] == 1 and runbook.public(row)["active"] is True
    done = runs.report(run["id"], "running", "Sent.", "coding", "s1", "adm1", now=4)
    assert done["state"] == "running" and runbook.public(done)["cancel_requested"] is True
    assert runs.report(run["id"], "completed", "Finished.", receipt=True, now=5)["state"] == "completed"
    _, other = runs.start("work", "o/r", 2, A, now=1)
    assert runs.cancel(other["id"], now=2)["state"] == "cancelled"
    claimed = runs.report(other["id"], detail="Sending.", sending=True, now=3)   # too late: the run is over
    assert claimed["state"] == "cancelled"


def test_cancel_decides_on_the_record_as_it_stands_inside_its_own_transaction(tmp_path, monkeypatch):
    # The page's claim lands after anything the cancel could have read earlier: the cancel must see the claim and
    # only ask, never settle the run as Cancelled while the prompt is about to be submitted.
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 3, A, now=1)
    stale = runs.get(run["id"])
    runs.report(run["id"], detail="Sending.", sending=True, now=2)
    monkeypatch.setattr(runs, "get", lambda rid: dict(stale))     # an outdated read must not drive the decision
    row = runs.cancel(run["id"], now=3)
    assert row["state"] == "queued" and row["cancel_requested"] == 1 and row["sending"] == 1
    assert runs.report(run["id"], "running", "Sent.", "coding", "s1", "adm1", now=4)["state"] == "running"


def test_a_run_claimed_for_sending_is_not_closed_by_the_unsent_window(tmp_path):
    # Claimed but never reported admitted: the gateway may have it, so a retry must not open a second run soon.
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 4, A, now=0)
    runs.report(run["id"], detail="Sending.", sending=True, now=1)
    assert runs.start("review", "o/r", 4, A, now=runbook.UNSENT + 10)[0] == "active"
    assert runs.start("review", "o/r", 4, A, now=runbook.STALE + 10)[0] == "retry"


# The rule every review round on this feature came back to: a run that may be in the gateway is never shown as over,
# and never retried as new work, on anything but the gateway's own receipt. These two tests walk every way a run can
# end and check the rule for each, rather than one race at a time.

def _ended(runs, how, number):
    """Open a run and end it one way; answer (run, whether it may be in the gateway, whether the gateway said so)."""
    _, run = runs.start("work", "o/r", number, A, now=0)
    rid = run["id"]
    claim = lambda: runs.report(rid, detail="Sending.", sending=True, now=1)
    admit = lambda: runs.report(rid, "running", "Sent.", "coding", "s1", "adm1", now=2)
    if how == "refused before sending":
        runs.report(rid, "failed", "No durable admission.", now=1)
    elif how == "cancelled before sending":
        runs.cancel(rid, now=1)
    elif how == "unsent window":
        runs.start("work", "o/r", number, A, now=runbook.UNSENT + 5)
    elif how == "submit answer lost":
        claim(); runs.report(rid, "failed", "The gateway did not confirm the request.", now=3)
    elif how == "window closed mid-send":
        claim(); runs.start("work", "o/r", number, A, now=runbook.STALE + 5)
    elif how == "admitted, then silence":
        claim(); admit(); runs.start("work", "o/r", number, A, now=runbook.STALE + 5)
    elif how == "admitted, gateway failed it":
        claim(); admit(); runs.report(rid, "failed", "The run ended: failed.", receipt=True, now=3)
    elif how == "admitted, gateway cancelled it":
        claim(); admit(); runs.report(rid, "cancelled", "Cancelled.", receipt=True, now=3)
    return runs.get(rid)


ENDINGS = {  # how it ended -> may the gateway hold it without having said how it ended?
    "refused before sending": False, "cancelled before sending": False, "unsent window": False,
    "submit answer lost": True, "window closed mid-send": True, "admitted, then silence": True,
    "admitted, gateway failed it": False, "admitted, gateway cancelled it": False,
}


@pytest.mark.parametrize("how", list(ENDINGS))
def test_a_retry_reuses_the_gateway_identity_exactly_when_the_gateway_may_hold_the_run(tmp_path, how):
    runs = runbook.Runs(tmp_path / "r.db")
    first = _ended(runs, how, 50)
    assert first["state"] in runbook.TERMINAL
    started, again = runs.start("work", "o/r", 50, A, retry=True, now=runbook.STALE + 10)
    assert started == "started" and again["id"] != first["id"]
    same = (again["request_id"], again["submission_id"]) == (first["request_id"], first["submission_id"])
    # Same ids: the gateway's durable admission answers with the prompt it already holds, so nothing runs twice.
    # Fresh ids only once nothing was sent or the gateway itself said the run is over.
    assert same is ENDINGS[how]


def test_a_run_claimed_but_never_confirmed_is_closed_and_retried_under_the_same_ids(tmp_path):
    # The window closed between the claim for sending and the gateway's answer (#14): nothing will report on this
    # run again, so it must not block its key for hours.
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 70, A, now=0)
    runs.report(run["id"], detail="Sending.", sending=True, now=1)
    # Still within the time a page takes to ask and ask again: left open, and a second start does not double it.
    assert runs.start("review", "o/r", 70, A, retry=True, now=1 + runbook.UNCONFIRMED - 1)[0] == "active"
    # Past it, a plain read closes it, so the row offers Retry without anyone pressing Start first.
    shown = runs.latest(now=1 + runbook.UNCONFIRMED)["o/r#70"]["review"]
    assert shown["state"] == "failed" and not shown["active"] and "same request" in shown["detail"]
    assert runs.active(now=1 + runbook.UNCONFIRMED) == []
    # Retry asks the gateway again under the same ids, so durable admission returns what it may already hold.
    started, again = runs.start("review", "o/r", 70, A, retry=True, now=2 + runbook.UNCONFIRMED)
    assert started == "started"
    assert (again["request_id"], again["submission_id"]) == (run["request_id"], run["submission_id"])


def test_an_admitted_run_is_not_closed_by_the_unconfirmed_window(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 71, A, now=0)
    runs.report(run["id"], detail="Sending.", sending=True, now=1)
    runs.report(run["id"], "running", "Sent.", "coding", "s1", "adm1", now=2)
    assert runs.latest(now=2 + runbook.UNCONFIRMED * 10)["o/r#71"]["review"]["state"] == "running"
    assert runs.latest(now=2 + runbook.STALE)["o/r#71"]["review"]["state"] == "failed"


def _admitted(tmp_path, number=80):
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("work", "o/r", number, A, now=0)
    runs.report(run["id"], detail="Sending.", sending=True, now=1)
    runs.report(run["id"], "running", "Sent.", "coding", "s1", "adm1", now=2)
    return runs, runs.get(run["id"])


def _store(run, **over):
    row = {"status": "terminal", "outcome": "completed", "target_session_id": "s1", "request_id": run["submission_id"], **over}
    return lambda profile, admission: row if (profile, admission) == ("coding", "adm1") else None


@pytest.mark.parametrize("why, over", [
    ("still running", {"status": "started"}), ("unknown to Hermes", None), ("another session's admission", {"target_session_id": "s2"}),
    ("another request's admission", {"request_id": "x" * 32}), ("store unreadable", "raise"),
])
def test_a_report_cannot_end_an_admitted_run_unless_hermes_store_shows_it_ended(tmp_path, why, over):
    # Whoever sends the report (the page, or anything else holding the dashboard token), an admitted run ends only
    # when Hermes' own store shows its admission ended, for this run's session and submission id.
    runs, run = _admitted(tmp_path)
    if over == "raise":
        def read(*_):
            raise OSError("locked")
    elif over is None:
        read = lambda *_: None
    else:
        read = _store(run, **over)
    for state in runbook.TERMINAL:
        got = service.run_report(run["id"], state, "Says the caller.", "coding", "s1", "adm1", runs=runs, read=read)["run"]
        assert got["state"] == "running" and got["detail"] == "Says the caller."


@pytest.mark.parametrize("outcome, asked, shown", [
    ("completed", False, "completed"), ("failed", False, "failed"), ("cancelled", False, "cancelled"),
    ("interrupted", False, "failed"), ("interrupted", True, "cancelled"), ("failed", True, "failed"), ("rejected", False, "failed"),
])
def test_an_admitted_run_ends_as_hermes_store_says_not_as_the_report_says(tmp_path, outcome, asked, shown):
    runs, run = _admitted(tmp_path)
    if asked:
        runs.cancel(run["id"], now=3)
    got = service.run_report(run["id"], "completed", "Says the caller.", runs=runs, read=_store(run, outcome=outcome))["run"]
    assert got["state"] == shown
    # Ended by Hermes' record, so a Retry gets fresh ids (the gateway holds nothing of this attempt any more).
    assert runs.get(run["id"])["settled_by"] == "gateway"


def test_the_report_route_takes_no_word_on_who_ended_a_run():
    api = (ROOT / "dashboard" / "plugin_api.py").read_text()
    body = api[api.index("class RunReport"):api.index("\n\n\n", api.index("class RunReport"))]
    route = api[api.index("def run_report"):api.index("\n\n\n", api.index("def run_report"))]
    assert "receipt" not in body and "receipt" not in route


def test_the_store_reader_answers_nothing_outside_hermes_or_for_a_missing_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "nohome"))
    assert ledger.read_admission("nobody-here", "adm1") is None


@pytest.mark.parametrize("state", runbook.TERMINAL)
def test_an_admitted_run_is_ended_only_by_the_gateways_receipt(tmp_path, state):
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 60, A, now=0)
    runs.report(run["id"], detail="Sending.", sending=True, now=1)
    runs.report(run["id"], "running", "Sent.", "coding", "s1", "adm1", now=2)
    # Lost contact, an unrecognized answer, a refused cancel: whatever the page concludes, the run stays open.
    held = runs.report(run["id"], state, "The page's own conclusion.", now=3)
    assert held["state"] == "running" and held["detail"] == "The page's own conclusion."
    assert runs.start("review", "o/r", 60, A, retry=True, now=4)[0] == "active"      # so no Retry either
    done = runs.report(run["id"], state, "From the receipt.", receipt=True, now=5)
    assert done["state"] == state and done["settled_by"] == "gateway"
    # The admission arriving with the terminal report (its first report was lost) still counts as the gateway's.
    _, late = runs.start("review", "o/r", 61, A, now=0)
    runs.report(late["id"], detail="Sending.", sending=True, now=1)
    row = runs.report(late["id"], state, "From the receipt.", "coding", "s1", "adm2", receipt=True, now=2)
    assert row["state"] == state and row["settled_by"] == "gateway" and row["admission_id"] == "adm2"


def test_cancel_before_sending_settles_here_and_after_sending_waits_for_the_gateway(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, unsent = runs.start("review", "o/r", 1, A, now=1)
    assert runs.cancel(unsent["id"], now=2)["state"] == "cancelled"
    _, sent = runs.start("work", "o/r", 1, A, now=1)
    runs.report(sent["id"], "running", session_id="s1", admission_id="adm1", profile="coding", now=2)
    row = runs.cancel(sent["id"], now=3)
    assert row["state"] == "running" and row["cancel_requested"] == 1  # not called cancelled until the gateway says so
    assert runs.report(sent["id"], "cancelled", "Cancelled.", receipt=True, now=4)["state"] == "cancelled"
    assert runs.cancel(sent["id"])["state"] == "cancelled"                # already over: nothing changes
    assert runs.cancel("nope") is None


def test_an_unsent_or_silent_run_is_closed_so_it_cannot_block_forever(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    runs.start("review", "o/r", 1, A, now=0)                                   # the window closed before it was sent
    assert runs.start("review", "o/r", 1, A, now=runbook.UNSENT - 1)[0] == "active"
    assert runs.start("review", "o/r", 1, A, now=runbook.UNSENT + 1)[0] == "retry"
    _, sent = runs.start("review", "o/r", 1, B, now=0)
    runs.report(sent["id"], "running", session_id="s", admission_id="adm", now=1)
    assert runs.start("review", "o/r", 1, B, now=runbook.STALE - 1)[0] == "active"
    how, row = runs.start("review", "o/r", 1, B, now=runbook.STALE + 2)
    assert how == "retry" and row["state"] == "failed"


def test_records_hold_no_credential_and_reasons_are_scrubbed(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, run = runs.start("review", "o/r", 1, A, "duckcatgnaf", now=1)
    row = runs.report(run["id"], "failed", "401 with token ghp_abcdefgh12345678 and Authorization: Bearer xyz", now=2)
    assert "ghp_" not in row["detail"] and "xyz" not in row["detail"] and "[removed]" in row["detail"]
    with sqlite3.connect(tmp_path / "r.db") as db:
        cols = [r[1] for r in db.execute("PRAGMA table_info(run)")]
    assert not {"prompt", "text", "token", "output", "command"} & set(cols)
    assert runs.report(run["id"], session_id="../../x", admission_id="a b", profile="Bad Profile")["session_id"] == ""


def test_an_unusable_file_starts_nothing(tmp_path):
    bad = tmp_path / "dir"
    bad.mkdir()
    runs = runbook.Runs(bad)
    assert runs.start("review", "o/r", 1, A) == ("error", None)
    assert runs.latest() == {} and runs.active() == [] and runs.get("x") is None


def test_latest_lists_the_newest_run_per_action_and_pull_request(tmp_path):
    runs = runbook.Runs(tmp_path / "r.db")
    _, a = runs.start("review", "o/r", 1, A, now=100)
    runs.report(a["id"], "failed", "x", now=101)
    runs.start("review", "o/r", 1, A, retry=True, now=102)
    runs.start("work", "o/r", 1, A, now=103)
    got = runs.latest(now=110)["o/r#1"]
    assert got["review"]["attempt"] == 2 and got["review"]["active"] and got["work"]["state"] == "queued"
    assert runs.latest(now=100 + runbook.KEEP + 500) == {}


# --------------------------------------------------------------------------- planning and starting through the service

def test_review_runs_detached_as_the_same_account_to_the_same_profile(env):
    out = start(env, "review")
    assert out["ok"] and out["started"] and out["run"]["state"] == "queued" and out["run"]["head"] == A
    plan = out["plan"]
    assert plan["target"] == {"type": "profile", "profile": "coding"} and plan["account"] == "duckcatgnaf"
    assert "t0ken" not in json.dumps(out) and "Do not approve, request changes, merge, push" in plan["prompt"]
    assert "Never print, copy or write a token" in plan["prompt"]
    assert out["run"]["account"] == "duckcatgnaf"


def test_self_review_is_still_refused_and_starts_no_run(env):
    fake, m, book, runs = env
    out = start(env, "review", account="catduck")   # catduck opened #7
    assert not out["ok"] and "opened this pull request" in out["message"]
    assert runs.latest() == {}
    m.conf = {**CONF, "review_account": "catduck"}
    out = start(env, "review")                       # the default opened it: the alternate stands in or none is used
    assert (not out["ok"]) or out["plan"]["account"].lower() != "catduck"
    assert not [r for by in runs.latest().values() for r in by.values() if r["account"].lower() == "catduck"]


def test_work_goes_to_the_recorded_session_with_the_fallback_ready(env):
    fake, m, book, runs = env
    book.record("catduck/app", 7, "sess-abc", "conv-1", "work")
    out = start(env, "work")
    assert out["ok"] and out["plan"]["route"] == "origin"
    assert out["plan"]["target"] == {"type": "session", "session_id": "sess-abc", "profile": "work"}
    assert out["plan"]["fallback"] == {"type": "profile", "profile": "coding"}
    assert "Do not merge, approve, mark ready" in out["plan"]["prompt"]


def test_work_without_an_origin_goes_to_the_fallback_profile(env):
    out = start(env, "work")
    assert out["ok"] and out["plan"]["route"] == "fallback" and out["plan"]["target"]["profile"] == "coding"


def test_work_is_still_only_for_your_own_pull_requests(env):
    out = start(env, "work", repo="catduck/app", number=9)  # opened by someone else in my repo
    assert not out["ok"] and "did not open" in out["message"]


def test_a_repeat_is_answered_with_the_active_run_and_sends_nothing(env):
    first = start(env, "review")
    again = start(env, "review")
    assert first["started"] and again["ok"] and not again["started"] and "plan" not in again
    assert again["run"]["id"] == first["run"]["id"] and "Already running" in again["message"]
    other = start(env, "work")
    assert other["started"]                     # a different action is not blocked


def test_the_double_click_window_no_longer_ends_the_guard(env):
    fake, m, book, runs = env
    first = start(env, "review")
    assert first["started"]
    # long after the old 30 second window the same head is still one run
    later = runbook.Runs(runs.path).start("review", "catduck/app", 7, A, now=10**10)
    assert later[0] in ("active", "retry")  # closed as unsent after UNSENT, never a second silent run
    assert start(env, "review")["run"]["id"] == first["run"]["id"]


def test_a_new_head_starts_a_fresh_run_and_a_finished_one_is_not_resent(env):
    fake, m, book, runs = env
    first = start(env, "review")
    service.run_report(first["run"]["id"], "completed", "Finished.", runs=runs)
    done = start(env, "review")
    assert done["ok"] and not done["started"] and "Already completed" in done["message"]
    fake.heads = {"catduck/app#7": B}
    new = start(env, "review")
    assert new["started"] and new["run"]["head"] == B and new["run"]["id"] != first["run"]["id"]


def test_retry_after_failure_is_explicit(env):
    fake, m, book, runs = env
    first = start(env, "work")
    service.run_report(first["run"]["id"], "failed", "refused", runs=runs)
    plain = start(env, "work")
    assert not plain["ok"] and not plain["started"] and "Retry" in plain["message"]
    again = start(env, "work", retry=True)
    assert again["started"] and again["run"]["attempt"] == 2


def test_nothing_starts_when_github_cannot_say_or_the_pull_request_is_closed(env):
    fake, m, book, runs = env
    fake.live["catduck/app#7"] = "closed"
    assert not start(env, "review")["ok"] and not start(env, "work")["ok"]
    fake.live["catduck/app#7"] = ""
    assert not start(env, "review")["ok"]
    fake.live.pop("catduck/app#7")
    fake.status = 500
    assert not start(env, "review")["ok"]
    assert runs.latest() == {}


def test_an_unreadable_head_or_unusable_record_starts_nothing(env, tmp_path):
    fake, m, book, runs = env
    fake.heads = {"catduck/app#7": "not-a-commit"}
    out = start(env, "review")
    assert not out["ok"] and "current commit" in out["message"] and runs.latest() == {}
    fake.heads = {}
    bad = tmp_path / "baddir"
    bad.mkdir()
    out = service.run_start("review", "catduck/app", 7, mirror=m, origins=book, runs=runbook.Runs(bad))
    assert not out["ok"] and "nothing was started" in out["message"]
    assert not service.run_start("merge", "catduck/app", 7, mirror=m, origins=book, runs=runs)["ok"]


def test_planning_for_a_run_reads_github_once_and_never_writes(env):
    fake, m, book, runs = env
    before = len(fake.calls)
    start(env, "review")
    new = fake.calls[before:]
    assert [(c[0], c[1]) for c in new] == [("GET", "/repos/catduck/app/pulls/7")]


def test_report_cancel_and_active_through_the_service(env):
    fake, m, book, runs = env
    run = start(env, "review")["run"]
    assert service.run_report(run["id"], "running", "Sent to coding.", "coding", "sess-1", "adm-1", runs=runs)["run"]["state"] == "running"
    assert [r["id"] for r in service.run_active(runs)["runs"]] == [run["id"]]
    assert service.run_cancel(run["id"], runs=runs)["run"]["cancel_requested"] is True
    assert service.run_report(run["id"], "cancelled", "Cancelled.", runs=runs)["run"]["state"] == "running"   # not the gateway's word
    # Hermes' store shows the admission ended: the run ends, as the store says (a cancel was asked, so Cancelled).
    store = lambda p, a: {"status": "terminal", "outcome": "interrupted", "target_session_id": "sess-1",
                          "request_id": run["submission_id"]} if (p, a) == ("coding", "adm-1") else None
    done = service.run_report(run["id"], "completed", "Says the page.", runs=runs, read=store)["run"]
    assert done["state"] == "cancelled" and done["detail"] == "Cancelled."
    assert service.run_active(runs)["runs"] == []
    for bad in (None, "", 5):
        assert not service.run_report(bad)["ok"] and not service.run_cancel(bad)["ok"]
    assert not service.run_report("unknown", "failed", runs=runs)["ok"]
    items = service.items(mirror=m, runs=runs)
    assert items["runs"]["catduck/app#7"]["review"]["state"] == "cancelled"


def test_an_automatic_send_shares_the_run_with_the_button(env, tmp_path):
    fake, m, book, runs = env
    led = sys.modules["advanced_github"].auto.Ledger(tmp_path / "origins.db")
    key = f"catduck/app#7@{A}:work"
    assert not service.auto_run("nonsense", led, runs)["ok"]
    assert not service.auto_run(key, led, runs)["ok"]                        # not a claimed row: no run
    led.queue("catduck/app", 7, A, "work", {"ok": True}, "q", 1.0)
    led.claim_queued({"catduck/app"}, 2.0)
    manual = start(env, "work")
    assert manual["started"]
    shared = service.auto_run(key, led, runs)
    assert shared["ok"] and not shared["started"] and shared["run"]["id"] == manual["run"]["id"]
    # A failed or cancelled earlier run for the same head starts nothing, so it is not a success.
    service.run_report(manual["run"]["id"], "failed", "Gateway refused.", runs=runs)
    again = service.auto_run(key, led, runs)
    assert not again["ok"] and again["retry"] is True and not again["started"]
    js = (ROOT / "desktop" / "plugin.js").read_text()
    assert "opened.retry ? { ok: false" in js and js.count("'/auto-ack'") == 1


# --------------------------------------------------------------------------- wiring

def test_routes_and_manifest(env):
    api = (ROOT / "dashboard" / "plugin_api.py").read_text()
    for route in ("/run-start", "/run-report", "/run-cancel", "/runs", "/auto-run"):
        assert f'"{route}"' in api, route
    manifest = (ROOT / "plugin.yaml").read_text()
    assert manifest.count("- on_kanban_dispatch_tick") == 2 and manifest.count("- post_tool_call") == 2  # no new hook
    assert 'requires_hermes: ">=1.0.0"' in manifest and "cron" not in manifest.lower()


def test_the_page_never_uses_the_foreground_chat():
    for brittle in ("host.newChat", "dispatchEvent", "querySelector", "KeyboardEvent"):
        assert brittle not in SRC, brittle
    # The composer and visible session opens belong to explicit local chats only, never to a background run.
    chat = SRC.split("// Review locally:")[1].split("// Review and agent work")[0]
    assert "host.composer" not in SRC.replace(chat, "")
    assert SRC.count("host.openSession(") == 3 and "host.openSession(" in chat and "function openResult" in SRC
    run_code = SRC.split("// Review and agent work")[1].split("function PrActions")[0]
    assert "host.navigate(" not in run_code and "ctx.os.openExternal" not in run_code
    assert "'/review-plan'" not in SRC and "'/agent-plan'" not in SRC
    api = (ROOT / "dashboard" / "plugin_api.py").read_text()
    assert '"/review-plan"' in api and '"/agent-plan"' in api                # planning routes stay for 1.0.0 callers


# --------------------------------------------------------------------------- the real page script under node

HARNESS = r"""
import plugin, { __t } from './plugin.mjs'
import { host, queryClient } from './sdk.mjs'
const out = {}
const FORBIDDEN = ['composer', 'newChat', 'navigate']
let calls, notes, restCalls, scripted, sock
const refusal = (reason, fields) => Object.assign(new Error(reason), { code: 4001, data: { reason, ...(fields ? { fields } : {}) } })
const unscoped = []   // every session or prompt call, across all scenarios, that did not name its profile
const reset = (over = {}) => {
  calls = []; notes = []; restCalls = []
  scripted = { receipts: [{ status: 'started' }], capabilities: ['durable-admission-v1', 'event-replay-v1'], routes: [{ connectionId: 'c1', mode: 'local', profile: 'coding', targetProfile: 'coding' },
    { connectionId: 'c1', mode: 'local', profile: 'work', targetProfile: 'work' }], fail: {}, seen: 0,
    // By default both profiles share the window's socket, as on a one-gateway install.
    primary: 'default', own: [], served: ['coding', 'work'], windowServes: null, windowConnection: 'c1', ...over }
  host.notified = notes
  host.navigated = 0; host.opened = []
  host.composer = new Proxy({}, { get() { host.foreground = (host.foreground || 0) + 1; return () => false } })
  host.newChat = () => { host.foreground = (host.foreground || 0) + 1 }
  host.navigate = () => { host.navigated++ }
  host.openSession = (sid, o) => { host.opened.push([sid, o]); return Promise.resolve() }
  host.profileRoutes = async () => scripted.routes
  host.retainProfile = async () => { calls.push(['retain']); return () => calls.push(['release']) }
  // Desktop (apps/desktop/src/store/gateway.ts, requestGatewayForAgent) adds `profile` to every call for a profile
  // that rides the window's primary socket without being the primary profile, and the gateway refuses any param on
  // runtime.describe (and a profile it does not serve). `sock` records what goes over the window's own socket.
  sock = []
  const gateway = async (served, method, params) => {
    if (scripted.fail[method]) throw new Error(scripted.fail[method])
    if (scripted.failTimes?.[method] > 0) { scripted.failTimes[method]--; throw new Error('socket closed') }
    if (method === 'runtime.describe') {
      const extra = Object.keys(params)
      if (extra.length) throw refusal('invalid_params', extra)
      return { capabilities: scripted.capabilities }
    }
    if (params.profile && !served.includes(params.profile)) throw refusal('profile_mismatch')
    if (method === 'session.list') return { sessions: [] }
    if (method === 'session.create') return { session_id: 'hidden-1' }
    if (method === 'session.resume') return { session_id: params.session_id }
    if (method === 'prompt.submit') return { admission_id: 'adm-1', status: 'queued' }
    if (method === 'prompt.cancel') return { status: 'terminal', outcome: 'cancelled' }
    if (method === 'prompt.receipt') return scripted.receipts.length > 1 ? scripted.receipts.shift() : scripted.receipts[0]
    return {}
  }
  host.requestProfile = async (route, method, params = {}) => {
    calls.push([method, params, route.profile])
    if (/^(session|prompt)\./.test(method) && params.profile !== route.profile) unscoped.push([method, params.profile, route.profile])
    const rides = route.profile !== scripted.primary && !scripted.own.includes(route.profile)
    return gateway(scripted.served, method, rides ? { ...params, profile: route.profile } : params)
  }
  host.getGateway = () => ({ request: async (method, params = {}) => {
    sock.push([method, params])
    return gateway(scripted.windowServes || scripted.served, method, params)
  } })
  host.state = { connectionId: { get: () => scripted.windowConnection } }
  host.foreground = 0
}
let hang = true   // the receipt loop waits forever between polls unless a test wants it to run to the end
const settle = () => new Promise(r => setImmediate(r))
const ctx = () => ({ setTimeout: fn => { if (!hang) fn(); return 0 }, rest: async (path, opts) => {
  restCalls.push([path, opts?.body])
  if (path === '/run-start') return scripted.start
  if (path === '/run-report') {
    let state = opts.body.state || 'running'
    let asked = false
    if (scripted.cancelOn && (opts.body.detail === 'Sending.' || opts.body.state === 'running') && ++scripted.seen === scripted.cancelOn) {
      // Before the claim for sending the backend settles the run; after it, a cancel only asks and the run stays open.
      if (opts.body.state === 'running') asked = true
      else state = 'cancelled'
    }
    if (scripted.holdOpen > 0 && ['completed', 'failed', 'cancelled'].includes(state)) { scripted.holdOpen--; state = 'running' }
    return { ok: true, run: { id: opts.body.run, state, cancel_requested: asked } }
  }
  if (path === '/run-cancel') return { ok: true, run: scripted.cancelled }
  return { ok: true }
} })
const run = (over = {}) => ({ id: 'r1', action: 'review', repo: 'o/r', number: 7, head: 'a'.repeat(40), request_id: 'req1', submission_id: 'sub1', ...over })
const plan = (target, extra = {}) => ({ ok: true, kind: 'review', prompt: 'PROMPT', target, fallback: { type: 'profile', profile: 'coding' }, message: 'Review sent.', ...extra })
const reports = () => restCalls.filter(c => c[0] === '/run-report').map(c => c[1])
const methods = () => calls.map(c => c[0])
const launch = async (...a) => { const r = await __t.launch(...a); await settle(); return r }
const foreground = () => host.foreground + host.navigated + host.opened.length

// ---- a profile target: describe, hidden session, submit; nothing foreground ---------------------------------
reset()
out.review = await launch(ctx(), { run: run(), plan: plan({ type: 'profile', profile: 'coding' }) })
out.reviewCalls = calls.filter(c => !['retain', 'release', 'prompt.receipt'].includes(c[0])).map(c => [c[0], c[1]])
out.reviewForeground = foreground()
out.reviewReports = reports().filter(r => r.session_id && String(r.detail).startsWith('Sent')).map(r => [r.state, r.session_id, r.admission_id, r.profile])

out.reviewSocket = sock

// ---- the capability check: which gateway answers, and when nothing is asked of the window's socket -------------
for (const [name, over] of [['ownSocket', { own: ['coding'] }], ['primaryProfile', { primary: 'coding' }],
  ['otherConnection', { windowConnection: 'c2' }], ['notServed', { windowServes: ['default'] }],
  ['unrelated', { own: ['coding'], fail: { 'runtime.describe': 'gateway on fire' } }],
  ['noWindowSocket', {}]]) {
  reset(over)
  if (name === 'noWindowSocket') host.getGateway = undefined
  const res = await launch(ctx(), { run: run(), plan: plan({ type: 'profile', profile: 'coding' }) })
  out[name] = { ok: res.ok, why: res.why, socket: sock.map(c => c[0]),
    sent: methods().filter(m => m === 'session.create' || m === 'prompt.submit'), last: reports().at(-1) }
}

// ---- the recorded session: resumed in the background, no new session ---------------------------------------
reset()
out.origin = await launch(ctx(), { run: run({ action: 'work' }), plan: plan({ type: 'session', session_id: 'sess-9', profile: 'work' }, { kind: 'agent' }) })
out.originMethods = methods().filter(m => !['retain', 'release', 'prompt.receipt'].includes(m))
out.originSubmit = calls.find(c => c[0] === 'prompt.submit')?.[1]
out.originForeground = foreground()

// ---- the recorded session cannot be used: fallback profile, still background, and it says so ---------------
reset({ fail: { 'session.resume': 'session gone' } })
out.fallback = await launch(ctx(), { run: run({ action: 'work' }), plan: plan({ type: 'session', session_id: 'sess-9', profile: 'work' }, { kind: 'agent' }) })
out.fallbackCalls = calls.filter(c => ['session.resume', 'session.create', 'prompt.submit'].includes(c[0])).map(c => [c[0], c[2]])
out.fallbackDetail = reports().find(r => r.session_id)?.detail
out.fallbackForeground = foreground()

// ---- no supported background API: refuse, send nothing, no foreground fallback ------------------------------
for (const [name, over] of [['noCap', { capabilities: ['event-replay-v1'] }], ['noList', { capabilities: undefined }],
  ['describeFails', { fail: { 'runtime.describe': 'boom' } }], ['noRoute', { routes: [] }]]) {
  reset(over)
  const res = await launch(ctx(), { run: run(), plan: plan({ type: 'profile', profile: 'coding' }) })
  out[name] = { ok: res.ok, why: res.why, methods: methods().filter(m => m !== 'retain' && m !== 'release'), foreground: foreground(),
    reports: reports().map(r => [r.state, r.detail]) }
}
reset(); const sdk = host.requestProfile; host.requestProfile = undefined
out.noApi = await launch(ctx(), { run: run(), plan: plan({ type: 'profile', profile: 'coding' }) })
out.noApiForeground = foreground(); host.requestProfile = sdk

// ---- a cancel that lands while the run is starting is honored at every step before and after admission ----------
for (const at of [1, 2, 3]) {
  reset({ cancelOn: at })
  const res = await launch(ctx(), { run: run({ id: `cx${at}` }), plan: plan({ type: 'profile', profile: 'coding' }) })
  out[`cancelAt${at}`] = { ok: res.ok, cancelled: !!res.cancelled, methods: methods().filter(m => !['retain', 'release'].includes(m)),
    failedReports: reports().filter(r => r.state === 'failed').length, foreground: foreground(), released: methods().includes('release'),
    claims: reports().filter(r => r.sending === true).length, endStates: reports().filter(r => r.state && r.state !== 'running').map(r => r.state) }
}
// Asked to cancel in the instant after the claim: the admitted prompt is interrupted and the receipt, not the
// request, decides the end state (the gateway may refuse the cancel or the prompt may have finished anyway).
for (const [name, receipts, fail] of [['cancelledByGateway', [{ status: 'terminal', outcome: 'cancelled' }], {}],
  ['finishedAnyway', [{ status: 'terminal', outcome: 'completed' }], {}],
  ['cancelRefused', [{ status: 'terminal', outcome: 'completed' }], { 'prompt.cancel': 'refused' }]]) {
  reset({ cancelOn: 3, receipts, fail }); hang = false
  const res = await launch(ctx(), { run: run({ id: `cy-${name}` }), plan: plan({ type: 'profile', profile: 'coding' }) }); hang = true
  out[name] = { ok: res.ok, note: res.note, methods: methods().filter(m => !['retain', 'release'].includes(m)),
    endStates: reports().filter(r => r.state && r.state !== 'running').map(r => r.state), cancelRequested: reports().at(-1)?.state }
}

// ---- start failures end in failed with a reason ---------------------------------------------------------------
for (const [name, fail] of [['createFails', { 'session.create': 'quota' }], ['submitFails', { 'prompt.submit': 'queue full' }]]) {
  reset({ fail }); hang = false
  const res = await launch(ctx(), { run: run(), plan: plan({ type: 'profile', profile: 'coding' }) }); hang = true
  out[name] = { ok: res.ok, why: res.why, last: reports().at(-1), released: methods().includes('release'), foreground: foreground(),
    submits: calls.filter(c => c[0] === 'prompt.submit').map(c => c[1].submission_id) }
}
// The answer to the submit is lost once: asked again under the same ids, the gateway's admission is used, no second prompt.
reset({ failTimes: { 'prompt.submit': 1 } }); hang = false
out.submitLostOnce = await launch(ctx(), { run: run({ id: 'lost-once' }), plan: plan({ type: 'profile', profile: 'coding' }) }); hang = true
out.submitLostOnceIds = calls.filter(c => c[0] === 'prompt.submit').map(c => [c[1].session_id, c[1].submission_id])
out.submitLostOnceStates = reports().filter(r => r.state).map(r => [r.state, r.admission_id ?? null])

// ---- following a run: queued, running, then the outcome ------------------------------------------------------------
let seq = 0
const follow = async (receipts, extra = {}) => {
  reset({ receipts }); hang = false
  await __t.follow(ctx(), run({ id: `f${++seq}`, session_id: 's', admission_id: 'adm-1', profile: 'coding', ...extra }))
  hang = true
  return reports().map(r => [r.state, r.detail])
}
out.followCompleted = await follow([{ status: 'queued' }, { status: 'started' }, { status: 'terminal', outcome: 'completed' }])
out.followFailed = await follow([{ status: 'started' }, { status: 'terminal', outcome: 'failed' }])
out.followCancelled = await follow([{ status: 'started' }, { status: 'terminal', outcome: 'cancelled' }])
out.followCancelRequested = await follow([{ status: 'terminal', outcome: 'interrupted' }], { cancel_requested: true })
out.followInterrupted = await follow([{ status: 'started' }, { status: 'terminal', outcome: 'interrupted' }])
out.followUnknown = await follow([{ status: 'unknown' }])
out.followUnknownPolls = calls.filter(c => c[0] === 'prompt.receipt').length
// Unknown and incomplete answers never end the run; the first answer the page recognizes does.
out.followUnknownThenDone = await follow([{ status: 'mystery' }, { status: 'terminal' }, { status: 'terminal', outcome: '' },
  { status: 'started' }, { status: 'terminal', outcome: 'completed' }])
out.followReceiptFlags = reports().filter(r => r.state).map(r => [r.state, 'receipt' in r, r.admission_id])
// The backend has not confirmed the end yet (Hermes' store does not show it): the page asks again until it does.
reset({ receipts: [{ status: 'terminal', outcome: 'completed' }], holdOpen: 2 }); hang = false
await __t.follow(ctx(), run({ id: 'held', session_id: 's', admission_id: 'adm-1', profile: 'coding' })); await settle(); hang = true
out.followHeld = { reports: reports().map(r => r.state), polls: calls.filter(c => c[0] === 'prompt.receipt').length }
reset({ receipts: [{ status: 'started' }], fail: { 'prompt.receipt': 'socket closed' } }); hang = false
await __t.follow(ctx(), run({ id: 'lost', session_id: 's', admission_id: 'adm-1', profile: 'coding' }))
out.followLost = reports().map(r => [r.state ?? null, r.detail])
out.followLostReceipts = methods().filter(m => m === 'prompt.receipt').length
out.followReleased = methods().filter(m => m === 'retain' || m === 'release'); hang = true
// Contact comes back: the receipt, not the outage, settles the run.
reset({ receipts: [{ status: 'started' }, { status: 'terminal', outcome: 'completed' }], failTimes: { 'prompt.receipt': 3 } }); hang = false
await __t.follow(ctx(), run({ id: 'back', session_id: 's', admission_id: 'adm-1', profile: 'coding' })); hang = true
out.followBack = reports().map(r => [r.state ?? null, r.detail])
// No route to the profile right now: left open, noted once; a run already showing the note is not touched again.
reset({ routes: [] })
await __t.follow(ctx(), run({ id: 'noroute', session_id: 's', admission_id: 'adm-1', profile: 'coding' }))
out.followNoRoute = reports().map(r => [r.state ?? null, r.detail])
reset({ routes: [] })
await __t.follow(ctx(), run({ id: 'noroute2', session_id: 's', admission_id: 'adm-1', profile: 'coding', detail: out.followNoRoute[0]?.[1] }))
out.followNoRouteAgain = reports().length

// ---- cancel: through the gateway's interrupt, never a claim the gateway did not make -------------------------------
reset({ receipts: [{ status: 'terminal', outcome: 'cancelled' }],
  cancelled: { id: 'c1', state: 'running', cancel_requested: true, profile: 'coding', session_id: 's', admission_id: 'adm-1' } })
hang = false
await __t.cancelRun(ctx(), run({ id: 'c1', session_id: 's', admission_id: 'adm-1', profile: 'coding' })); await settle(); hang = true
out.cancel = { methods: methods().filter(m => m.startsWith('prompt')), states: reports().map(r => r.state), foreground: foreground() }
reset({ cancelled: { id: 'r1', state: 'cancelled', admission_id: '' } })
await __t.cancelRun(ctx(), run())
out.cancelUnsent = { methods: methods(), reports: reports().length }
reset({ fail: { 'prompt.cancel': 'refused' }, cancelled: { id: 'r1', state: 'running', cancel_requested: true, profile: 'coding', session_id: 's', admission_id: 'adm-1' } })
await __t.cancelRun(ctx(), run())
out.cancelFails = { notes: notes.map(n => n.kind), stateReports: reports().filter(r => r.state).length, detail: reports().at(-1)?.detail }

// ---- startRun: an active or finished run starts nothing ---------------------------------------------------------------
reset({ start: { ok: true, started: false, run: run(), message: 'Already running for this commit.' } })
out.again = await __t.startRun(ctx(), 'review', { repo: 'o/r', number: 7 })
out.againMethods = methods(); out.againNotes = notes.map(n => n.message)
reset({ start: { ok: false, message: 'catduck opened this pull request, so it cannot review it.' } })
out.refused = await __t.startRun(ctx(), 'review', { repo: 'o/r', number: 7 })
out.refusedMethods = methods(); out.refusedNotes = notes.map(n => n.message)
reset({ start: { ok: true, started: true, run: run(), plan: plan({ type: 'profile', profile: 'coding' }), message: 'Review as duckcatgnaf sent to coding.' } })
out.fresh = await __t.startRun(ctx(), 'review', { repo: 'o/r', number: 7 }, { account: 'duckcatgnaf' }); await settle()
out.freshBody = restCalls[0][1]; out.freshNotes = notes.map(n => [n.kind, n.message]); out.freshForeground = foreground()

// ---- the row: status, Cancel while going, Open result only on demand -----------------------------------------------------
const walk = (n, fn) => { if (n && typeof n === 'object') { fn(n); [].concat(n.props?.children ?? []).forEach(c => walk(c, fn)) } }
const labels = tree => { const l = []; walk(tree, n => { if (n.type === __t.Button) l.push(n.props.children) }); return l }
const texts = tree => { const l = []; walk(tree, n => { if (typeof n === 'string') l.push(n) ; if (n.props && typeof n.props.children === 'string') l.push(n.props.children) }); return l }
reset()
const row = r => __t.RunStatus({ ctx: ctx(), run: r, retry: () => {} })
const base = { action: 'review', detail: 'x', session_id: 'sess-1', profile: 'coding', cancel_requested: false }
out.rowQueued = labels(row({ ...base, state: 'queued', active: true }))
out.rowRunning = labels(row({ ...base, state: 'running', active: true }))
out.rowDone = labels(row({ ...base, state: 'completed', active: false }))
out.rowFailed = labels(row({ ...base, state: 'failed', active: false }))
out.rowFailedNoSession = labels(row({ ...base, state: 'failed', active: false, session_id: '' }))
out.rowText = texts(row({ ...base, state: 'running', active: true }))
out.rowNothing = __t.RunStatus({ ctx: ctx(), run: null, retry: () => {} })
out.openedBeforeClick = host.opened.length
const done = row({ ...base, state: 'completed', active: false })
let open; walk(done, n => { if (n.type === __t.Button && n.props.children === 'Open result') open = n })
open.props.onClick()
out.openedAfterClick = host.opened

// ---- credentials never appear in what is sent to the gateway or the backend ---------------------------------------------------
reset()
await launch(ctx(), { run: run(), plan: plan({ type: 'profile', profile: 'coding' }) })
out.sentText = JSON.stringify([calls, restCalls])
out.unscoped = unscoped
console.log(JSON.stringify(out))
"""


def _run(tmp_path):
    names = [n.strip() for n in re.search(r"import\s*\{([^}]*)\}\s*from\s*'@hermes/plugin-sdk'", SRC).group(1).split(",") if n.strip()]
    areas = {"ROUTES_AREA": "routes", "PALETTE_AREA": "palette", "SIDEBAR_NAV_AREA": "nav"}
    lines = []
    for n in names:
        if n in areas:
            lines.append(f"export const {n} = {areas[n]!r}")
        elif n == "atom":
            lines.append("export const atom = v => { let x = v; return { get: () => x, set: n => { x = n } } }")
        elif n == "host":
            lines.append("export const host = { navigate() {}, notified: [], notify(m) { host.notified.push(m) }, notifyError() {} }")
        elif n == "queryClient":
            lines.append("export const queryClient = { invalidateQueries() {} }")
        else:
            lines.append(f"export const {n} = function {n}() {{ return null }}")
    (tmp_path / "sdk.mjs").write_text("\n".join(lines))
    (tmp_path / "react.mjs").write_text("export const useState = (...a) => globalThis.__hooks.useState(...a)")
    (tmp_path / "jsx.mjs").write_text("export const jsx = (type, props, key) => ({ type, props, key }); export const jsxs = jsx")
    source = (SRC.replace("'@hermes/plugin-sdk'", "'./sdk.mjs'").replace("from 'react'", "from './react.mjs'")
              .replace("'react/jsx-runtime'", "'./jsx.mjs'"))
    source += ("\nimport * as __sdk from './sdk.mjs'\nexport const __t = { startRun, launch, cancelRun, follow, RunStatus, "
               "Button: __sdk.Button }\n")
    (tmp_path / "plugin.mjs").write_text("globalThis.document = { createElement: () => ({ remove() {} }), head: { append() {} } }\n" + source)
    (tmp_path / "run.mjs").write_text(HARNESS)
    done = subprocess.run(["node", "run.mjs"], cwd=tmp_path, text=True, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("background"))


@needs_node
def test_every_session_and_prompt_call_names_the_profile_it_is_for(page):
    # One connection can serve several profiles, and the gateway scopes a call by its profile field. Every session
    # and prompt call in every scenario (start, fallback, follow, cancel during and after sending) must carry the
    # profile of the route it goes to, or it would reach another profile's sessions.
    assert page["unscoped"] == []


def test_review_runs_through_a_hidden_session_without_any_foreground_call(page):
    assert page["review"]["ok"] is True and page["reviewForeground"] == 0
    names = [c[0] for c in page["reviewCalls"]]
    assert names == ["runtime.describe", "session.create", "prompt.submit"]
    create = page["reviewCalls"][1][1]
    assert create["hidden"] is True and create["request_id"] == "req1" and create["profile"] == "coding"
    submit = page["reviewCalls"][2][1]
    assert submit["submission_id"] == "sub1" and submit["session_id"] == "hidden-1" and submit["text"] == "PROMPT"
    assert page["reviewReports"] == [["running", "hidden-1", "adm-1", "coding"]]


@needs_node
def test_work_goes_to_the_recorded_session_in_the_background(page):
    assert page["origin"]["ok"] is True and page["originForeground"] == 0
    assert page["originMethods"] == ["runtime.describe", "session.resume", "prompt.submit"]  # no new session
    assert page["originSubmit"]["session_id"] == "sess-9" and page["originSubmit"]["profile"] == "work"


@needs_node
def test_an_unusable_session_falls_back_to_the_fallback_profile_still_detached_and_says_so(page):
    assert page["fallback"]["ok"] is True and page["fallbackForeground"] == 0
    assert page["fallbackCalls"] == [["session.resume", "work"], ["session.create", "coding"], ["prompt.submit", "coding"]]
    assert "could not be used in the background" in page["fallbackDetail"] and "coding" in page["fallbackDetail"]


@needs_node
@pytest.mark.parametrize("name", ["noCap", "noList", "describeFails", "noRoute"])
def test_without_a_supported_background_api_nothing_is_sent_and_there_is_no_foreground_fallback(page, name):
    got = page[name]
    assert got["ok"] is False and got["foreground"] == 0
    assert not {"session.create", "session.resume", "prompt.submit"} & set(got["methods"])
    assert got["reports"] and got["reports"][-1][0] == "failed" and got["reports"][-1][1]


@needs_node
def test_a_profile_sharing_the_window_socket_is_described_there_and_proven_served(page):
    # Desktop adds `profile` to runtime.describe for this profile and the gateway refuses it (0.3.3 sent nothing).
    assert page["reviewSocket"] == [["runtime.describe", {}], ["session.list", {"limit": 1, "profile": "coding"}]]


@needs_node
@pytest.mark.parametrize("name", ["ownSocket", "primaryProfile"])
def test_a_profile_with_no_added_param_is_described_on_its_own_route(page, name):
    assert page[name]["ok"] is True and page[name]["socket"] == []


@needs_node
@pytest.mark.parametrize("name,socket,error", [
    ("otherConnection", [], "invalid_params"),
    ("notServed", ["runtime.describe", "session.list"], "profile_mismatch"),
    ("unrelated", [], "gateway on fire"),
    ("noWindowSocket", [], "invalid_params")])
def test_any_other_answer_stays_a_refusal_and_shows_the_gateway_error(page, name, socket, error):
    got = page[name]
    assert got["ok"] is False and got["sent"] == [] and got["socket"] == socket
    assert got["why"] == f"The gateway did not describe its capabilities, so nothing was started ({error})."
    assert got["last"]["state"] == "failed" and got["last"]["detail"] == got["why"]


@needs_node
def test_a_host_without_profile_requests_refuses_instead_of_using_the_composer(page):
    assert page["noApi"]["ok"] is False and "cannot run work in the background" in page["noApi"]["why"]
    assert page["noApiForeground"] == 0


@needs_node
def test_a_cancel_during_startup_never_sends_and_stops_anything_already_admitted(page):
    # Cancelled before the session exists, and again right before the prompt: nothing is submitted.
    first, second, third = page["cancelAt1"], page["cancelAt2"], page["cancelAt3"]
    assert first["methods"] == ["runtime.describe"]
    assert second["methods"] == ["runtime.describe", "session.create"]
    for got in (first, second):
        assert got["ok"] is False and got["cancelled"] is True and got["failedReports"] == 0
        assert "prompt.submit" not in got["methods"] and got["foreground"] == 0 and got["released"] is True
    for got in (first, second):
        assert got["claims"] == (0 if got is first else 1)
    # Asked in the instant after the run was claimed: the admitted prompt is interrupted and the gateway's receipt
    # (not the request) settles the run, so a refused cancel or a prompt that finished anyway is never "Cancelled".
    assert third["ok"] is True and third["failedReports"] == 0 and third["foreground"] == 0
    assert third["methods"][:4] == ["runtime.describe", "session.create", "prompt.submit", "prompt.cancel"]
    assert "prompt.receipt" in third["methods"] and third["claims"] == 1 and third["endStates"] == []
    assert page["cancelledByGateway"]["endStates"] == ["cancelled"]
    assert page["finishedAnyway"]["endStates"] == ["completed"]
    assert page["cancelRefused"]["endStates"] == ["completed"] and page["cancelRefused"]["ok"] is True
    assert "Cancelling" in page["cancelledByGateway"]["note"]


@needs_node
def test_start_failures_end_failed_with_a_reason_and_release_the_socket(page):
    for name, text in (("createFails", "quota"), ("submitFails", "queue full")):
        got = page[name]
        assert got["ok"] is False and got["foreground"] == 0 and text in got["why"]
        assert got["last"]["state"] == "failed" and text in got["last"]["detail"] and got["released"] is True


@needs_node
def test_a_lost_submit_answer_is_asked_again_under_the_same_ids_and_never_sends_twice(page):
    # Every attempt uses the run's one submission id, so the gateway answers a repeat with the admission it made.
    assert page["submitFails"]["submits"] == ["sub1"] * 4
    assert "Retry asks again under the same request" in page["submitFails"]["why"]
    assert page["submitLostOnce"]["ok"] is True
    assert page["submitLostOnceIds"] == [["hidden-1", "sub1"], ["hidden-1", "sub1"]]
    assert page["submitLostOnceStates"][0] == ["running", "adm-1"]
    assert all(s != "failed" for s, _ in page["submitLostOnceStates"])


@needs_node
def test_status_follows_the_gateway_receipt_to_each_end_state(page):
    assert [s for s, _ in page["followCompleted"]] == ["queued", "running", "completed"]
    assert [s for s, _ in page["followFailed"]] == ["running", "failed"] and "failed" in page["followFailed"][-1][1]
    assert [s for s, _ in page["followCancelled"]] == ["running", "cancelled"]
    assert [s for s, _ in page["followCancelRequested"]] == ["cancelled"]
    # Interrupted by the gateway with no cancel from this run (a restart, a stop elsewhere) is a failure, not Cancelled.
    assert page["followInterrupted"][-1] == ["failed", "The gateway interrupted the run before it finished."]
    # An answer the page does not recognize is not an outcome: noted once, the run stays open and polling goes on.
    assert [s for s, _ in page["followUnknown"]] == [None] and "does not recognize" in page["followUnknown"][0][1]
    assert page["followUnknownPolls"] == 3000
    assert [s for s, _ in page["followUnknownThenDone"]] == [None, "running", "completed"]
    # Only the terminal report carries the receipt mark, and every report carries the admission it is about.
    # The page claims nothing about who ended a run: every report carries the admission, none a receipt mark.
    assert page["followReceiptFlags"] == [["running", False, "adm-1"], ["completed", False, "adm-1"]]
    # Until the backend's record shows the end (Hermes' store confirmed it), the page keeps asking.
    assert page["followHeld"] == {"reports": ["completed"] * 3, "polls": 3}
    # Losing contact is not an outcome: no Failed (which would allow a duplicate Retry), one note, and polling goes on.
    assert all(s is None for s, _ in page["followLost"]) and len(page["followLost"]) == 1
    assert "Lost contact" in page["followLost"][0][1] and page["followLostReceipts"] == 3000
    assert page["followBack"][0][0] is None and "Lost contact" in page["followBack"][0][1]
    assert [s for s, _ in page["followBack"][1:]] == ["running", "completed"]
    assert page["followNoRoute"] == [[None, page["followLost"][0][1]]] and page["followNoRouteAgain"] == 0
    assert page["followReleased"].count("retain") == page["followReleased"].count("release") == 1


@needs_node
def test_cancel_uses_the_gateways_interrupt_and_reports_only_what_it_says(page):
    assert page["cancel"]["methods"] == ["prompt.cancel", "prompt.receipt"] and page["cancel"]["foreground"] == 0
    assert page["cancel"]["states"] == ["cancelled"]            # from the gateway's own receipt
    assert page["cancelUnsent"] == {"methods": [], "reports": 0}  # settled by the backend, nothing to interrupt
    assert page["cancelFails"]["notes"] == ["error"] and page["cancelFails"]["stateReports"] == 0
    assert "did not confirm" in page["cancelFails"]["detail"]


@needs_node
def test_a_repeat_a_refusal_and_a_fresh_start(page):
    assert page["again"] == {"ok": True, "started": False} and page["againMethods"] == []
    assert page["againNotes"] == ["Already running for this commit."]
    assert page["refused"] == {"ok": False} and page["refusedMethods"] == []
    assert "cannot review it" in page["refusedNotes"][0]
    assert page["fresh"] == {"ok": True, "started": True} and page["freshForeground"] == 0
    assert page["freshBody"] == {"action": "review", "repo": "o/r", "number": 7, "account": "duckcatgnaf"}
    assert page["freshNotes"] == [["info", "Review as duckcatgnaf sent to coding."]]   # one short confirmation


@needs_node
def test_the_row_shows_status_and_opens_the_result_only_when_chosen(page):
    assert page["rowQueued"] == ["Cancel"] and page["rowRunning"] == ["Cancel"]
    assert page["rowDone"] == ["Open result"] and page["rowFailed"] == ["Open result", "Retry"]
    assert page["rowFailedNoSession"] == ["Retry"] and page["rowNothing"] is None
    assert any("Review: Running" in t for t in page["rowText"])
    assert page["openedBeforeClick"] == 0
    assert page["openedAfterClick"] == [["sess-1", {"profile": "coding"}]]


@needs_node
def test_no_credential_reaches_the_gateway_or_the_backend(page):
    assert not re.search(r"(?i)ghp_|github_pat_|token|authorization|password", page["sentText"])
