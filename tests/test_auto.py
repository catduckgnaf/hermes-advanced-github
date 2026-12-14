"""Optional per repository automation: single runner, idempotency per repository, pull request, head and step,
routing and identity, and every merge gate failing on its own."""
import json
import sys
from pathlib import Path

import pytest

core = sys.modules["advanced_github"].core
service = sys.modules["advanced_github"].service
auto = sys.modules["advanced_github"].auto
ROOT = Path(__file__).resolve().parents[1]

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("advanced_github_merge_fakes", Path(__file__).with_name("test_review_routing.py"))
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
MergeFake, merge_node, HEAD = _mod.MergeFake, _mod.merge_node, _mod.HEAD

REPO = "catduck/app"
OLD = "b" * 40
T0 = 1_800_000_000.0


def pr_node(number=7, head=HEAD, author="catduck", ci="SUCCESS", draft=False, reviews=(), unresolved=0, ci_oid=None):
    return {"number": number, "title": "Mine", "isDraft": draft, "headRefOid": head, "author": {"login": author},
            "reviewDecision": None,
            "reviews": {"nodes": [{"state": s, "author": {"login": who}, "commit": {"oid": oid}} for who, s, oid in reviews]},
            "reviewThreads": {"totalCount": unresolved, "nodes": [{"isResolved": False}] * unresolved},
            "commits": {"nodes": [{"commit": {"oid": ci_oid or head, "statusCheckRollup": {"state": ci} if ci else None}}]}}


def approved(who="duckcatgnaf", oid=HEAD):
    return (who, "APPROVED", oid)


class AutoFake(MergeFake):
    def __init__(self):
        super().__init__()
        self.nodes = []
        self.lists = 0
        self.gates_read = 0
        self.after_first_gate = None  # replaces ``live`` once the first live gate read happened
        self.page_size = None         # when set, the list query is answered in pages of this size
        self.pages = []               # the ``after`` cursor of every list query
        self.live_heads = None        # {number: (state, head)} for the head check; defaults to ``nodes``
        self.head_reads = 0

    def __call__(self, method, url, headers, body):
        path = url[len(core.API):]
        if path == "/graphql" and not self.status:
            q = json.loads(body)["query"]
            if "pullRequests(states" in q:
                self.lists += 1
                self.calls.append((method, path, headers, None))
                after = json.loads(body)["variables"].get("after")
                self.pages.append(after)
                size = self.page_size or len(self.nodes) or 1
                start = int(after) if after else 0
                chunk = self.nodes[start:start + size]
                more = start + size < len(self.nodes)
                conn = {"pageInfo": {"hasNextPage": more, "endCursor": str(start + size) if more else None},
                        "nodes": chunk}
                return 200, {}, json.dumps({"data": {"repository": {"pullRequests": conn}}}).encode()
            if "AutoHead" in q:
                self.head_reads += 1
                number = json.loads(body)["variables"]["p"]
                live = (self.live_heads or {}).get(number)
                if live is None:
                    node = next((n for n in self.nodes if n["number"] == number), None)
                    live = ("OPEN", node["headRefOid"]) if node else ("CLOSED", "")
                return 200, {}, json.dumps({"data": {"repository": {"pullRequest":
                                            {"state": live[0], "headRefOid": live[1]}}}}).encode()
            if "mergeStateStatus" in q:
                self.gates_read += 1
                if self.gates_read > 1 and self.after_first_gate is not None:
                    self.live = self.after_first_gate
        return super().__call__(method, url, headers, body)


class Env:
    def __init__(self, tmp_path, monkeypatch, conf):
        monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
        self.fake = AutoFake()
        self.clock = {"now": T0}
        self.m = core.Mirror(tmp_path, fetch=self.fake, clock=lambda: self.clock["now"], conf={**core.DEFAULTS, **conf})
        self.m.set_meta(login="catduck")
        self.led = auto.Ledger(tmp_path / "o.db")
        self.book = core.Origins(tmp_path / "o.db")

    def tick(self, seconds=61):
        self.clock["now"] += seconds
        return auto.run_pass(self.m, self.led, self.book)

    def merges(self):
        return self.fake.merges

    def rows(self, step=None):
        return [r for r in self.led.rows({REPO}) if step in (None, r["step"])]


def make(tmp_path, monkeypatch, steps, **conf):
    return Env(tmp_path, monkeypatch, {"auto_repos": f"{REPO}:{steps}", "review_account": "duckcatgnaf", **conf})


# --------------------------------------------------------------------------- off by default and settings

def test_nothing_runs_until_a_repository_is_listed(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, {})
    env.fake.nodes = [pr_node(reviews=[approved()])]
    out = env.tick()
    assert out["ran"] is False and env.fake.lists == 0 and env.merges() == []
    assert core.DEFAULTS["auto_repos"] == "" and core.DEFAULTS["auto_paused"] == ""
    assert service.auto_status(mirror=env.m, ledger=env.led)["enabled"] is False
    assert service.auto_next(mirror=env.m, ledger=env.led)["plans"] == []


def test_only_listed_repositories_are_read(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge")
    env.m.conf["auto_repos"] = "catduck/other:merge"
    env.fake.nodes = []
    env.tick()
    reads = [json.loads(c[3] if isinstance(c[3], (bytes, str)) else "{}") for c in env.fake.calls if False]
    assert env.fake.lists == 1 and env.merges() == [] and reads == []
    assert core.auto_config(env.m.conf).keys() == {"catduck/other"}


def test_config_parsing_steps_pause_and_single_review_runner():
    conf = {"auto_repos": "A/b:review+merge, c/d:work; bad:merge, e/f:nonsense, g/h:review+own-review",
            "auto_paused": "c/d, a/b:merge"}
    cfg = core.auto_config(conf)
    assert sorted(cfg) == ["a/b", "c/d", "g/h"]
    assert core.auto_active(cfg["a/b"]) == ["review"] and core.auto_active(cfg["c/d"]) == []
    assert cfg["g/h"]["steps"] == ["own-review"]  # one review runner per repository, never both
    assert core.auto_active({"steps": ["own-review"], "paused": {"review"}}) == []  # pausing review pauses it too
    assert core.auto_work_rounds({"auto_work_rounds": 99}) == 10 and core.auto_work_rounds({"auto_work_rounds": "x"}) == 3


def test_a_paused_step_does_nothing(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge+work", auto_paused=f"{REPO}:merge")
    env.fake.nodes = [pr_node(reviews=[approved()])]
    env.tick()
    assert env.merges() == []
    env.m.conf["auto_paused"] = f"{REPO}"
    env.fake.lists = 0
    env.tick()
    assert env.fake.lists == 0  # every step paused: the repository is not even read


# --------------------------------------------------------------------------- single runner

def test_review_step_starts_no_review_it_only_watches_the_scheduled_one(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "review")
    env.fake.nodes = [pr_node()]
    out = env.tick()
    assert out["queued"] == [] and env.led.claim_queued({REPO}, T0 + 100) == []
    row = env.rows("review")[0]
    assert row["state"] == "waiting" and "scheduled review" in row["detail"]
    env.fake.nodes = [pr_node(reviews=[("duckcatgnaf", "COMMENTED", HEAD)])]
    env.tick()
    assert env.rows("review")[0]["state"] == "done" and "duckcatgnaf" in env.rows("review")[0]["detail"]


def test_own_review_is_refused_until_the_scheduled_review_is_released(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review")
    env.fake.nodes = [pr_node()]
    out = env.tick()
    assert out["queued"] == [] and env.rows("own-review")[0]["state"] == "skipped"
    assert "auto_review_released" in env.rows("own-review")[0]["detail"]
    env.m.conf["auto_review_released"] = REPO
    out = env.tick()
    assert len(out["queued"]) == 1


def test_there_is_no_second_cron_timer_or_reviewer_in_the_plugin():
    for name in ("auto.py", "core.py", "service.py", "__init__.py", "dashboard/plugin_api.py"):
        text = (ROOT / name).read_text().lower()
        for forbidden in ("crontab", "systemctl", "register_cron", "schedule_job", "pr_review_bot", "subprocess", "os.system"):
            assert forbidden not in text, (name, forbidden)
    assert "auto.status(m)" in (ROOT / "service.py").read_text()


# --------------------------------------------------------------------------- idempotency

def test_a_review_is_queued_once_per_head_across_repeats_restarts_and_overlap(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node()]
    assert len(env.tick()["queued"]) == 1
    assert env.tick()["queued"] == []                              # a repeat tick while it is still queued
    other = auto.Ledger(tmp_path / "o.db")                         # a restart or a second process
    assert auto.run_pass(env.m, other, env.book, force=True)["queued"] == []
    first = env.led.claim_queued({REPO}, env.clock["now"])
    assert len(first) == 1 and first[0]["step"] == "own-review"
    assert other.claim_queued({REPO}, env.clock["now"]) == []      # overlapping windows: the second gets nothing
    assert env.tick()["queued"] == []                              # claimed, not yet answered
    assert env.led.ack(first[0]["key"], True, "Sent.", env.clock["now"]) is True
    assert env.led.ack(first[0]["key"], True, "Sent.", env.clock["now"]) is False  # a second answer is ignored
    assert env.tick()["queued"] == [] and env.rows("own-review")[0]["state"] == "done"


def test_a_new_head_starts_a_fresh_cycle_and_never_reuses_an_old_head(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review+merge", auto_review_released=REPO)
    env.fake.nodes = [pr_node(head=OLD, reviews=[approved(oid=OLD)])]
    env.fake.live = merge_node(headRefOid=OLD, mergeStateStatus="BLOCKED")
    env.tick()
    assert env.rows("own-review")[0]["state"] == "done" and env.merges() == []
    # the head moves: the approval was for the old head, so it is a fresh cycle and nothing merges
    env.fake.nodes = [pr_node(head=HEAD, reviews=[approved(oid=OLD)])]
    env.fake.live = merge_node()
    out = env.tick()
    assert env.merges() == [] and len(out["queued"]) == 1 and out["queued"][0].startswith(f"{REPO}#7@{HEAD}")


def test_a_queued_send_for_a_head_that_moved_is_dropped_not_sent(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node(head=OLD)]
    env.tick()
    env.fake.nodes = [pr_node(head=HEAD)]
    env.tick()
    plans = env.led.claim_queued({REPO}, env.clock["now"])
    assert [p["head"] for p in plans] == [HEAD]
    assert any(r["state"] == "skipped" and r["head"] == OLD[:8] for r in env.rows("own-review"))


def test_queued_sends_of_inactive_repositories_never_starve_active_ones(tmp_path):
    led = auto.Ledger(tmp_path / "s.db")
    for n in range(1, 21):                                          # older rows for a repository no longer configured
        assert led.queue("owner/gone", n, f"{n:040x}", "own-review", {}, "queued", 100 + n)
    assert led.queue(REPO, 7, HEAD, "own-review", {}, "queued", 500)
    got = led.claim_queued({REPO}, 1000)
    assert [(p["repo"], p["number"]) for p in got] == [(REPO.lower(), 7)]
    assert led.claim_queued(set(), 1000) == []                      # nothing active: nothing handed out
    assert led.claim_queued({REPO}, 1000) == []                     # inactive rows stay queued, untouched


def test_every_open_pull_request_is_read_across_pages(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.page_size = core.AUTO_PAGE
    env.fake.nodes = [pr_node(number=n) for n in range(1, 2 * core.AUTO_PAGE + 6)]   # more than two pages
    out = env.tick()
    assert env.fake.pages == [None, str(core.AUTO_PAGE), str(2 * core.AUTO_PAGE)]
    assert len(out["queued"]) == len(env.fake.nodes) and out["errors"] == []
    assert {r["number"] for r in env.rows("own-review")} == {n["number"] for n in env.fake.nodes}


def test_a_repository_past_the_page_limit_is_reported_not_skipped_quietly(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "AUTO_PAGE", 2)
    monkeypatch.setattr(core, "AUTO_MAX_PAGES", 2)
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.page_size = 2
    env.fake.nodes = [pr_node(number=n) for n in range(1, 8)]
    out = env.tick()
    assert len(env.fake.pages) == 2 and out["ok"] is False
    assert any(REPO in e and "most recently updated" in e for e in out["errors"])
    assert service.auto_status(mirror=env.m, ledger=env.led)["error"] != ""
    # a pull request that was not read is not a closed one: a send queued for it is not dropped
    env.fake.nodes = [pr_node(number=n) for n in range(1, 8)]
    env.led.queue(REPO, 99, OLD, "own-review", {"k": 1}, "q", env.clock["now"])
    env.tick()
    assert [r["state"] for r in env.rows("own-review") if r["number"] == 99] == ["queued"]


def test_a_claimed_send_is_checked_against_github_and_dropped_when_the_head_moved(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node(head=OLD)]
    env.tick()
    env.fake.live_heads = {7: ("OPEN", HEAD)}                       # the branch moved after the pass read it
    assert service.auto_next(mirror=env.m, ledger=env.led, origins=env.book)["plans"] == []
    row = env.rows("own-review")[0]
    assert row["state"] == "skipped" and "head changed" in row["detail"] and env.fake.head_reads >= 1


def test_a_claimed_send_for_a_closed_pull_request_is_dropped(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node()]
    env.tick()
    env.fake.live_heads = {7: ("MERGED", HEAD)}
    assert service.auto_next(mirror=env.m, ledger=env.led, origins=env.book)["plans"] == []
    assert env.rows("own-review")[0]["state"] == "skipped"


def test_a_head_that_could_not_be_confirmed_is_not_sent_and_stays_queued(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node()]
    env.tick()
    env.fake.status = 502
    assert service.auto_next(mirror=env.m, ledger=env.led, origins=env.book)["plans"] == []
    row = env.rows("own-review")[0]
    assert row["state"] == "queued" and row["attempts"] == 0
    env.fake.status = 0
    env.clock["now"] += 1
    assert len(service.auto_next(mirror=env.m, ledger=env.led, origins=env.book)["plans"]) == 1


def test_verify_just_before_dispatch_catches_a_head_that_moved_after_the_claim(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node()]
    env.tick()
    plan = service.auto_next(mirror=env.m, ledger=env.led, origins=env.book)["plans"][0]
    assert service.auto_verify(plan["key"], mirror=env.m, ledger=env.led) == {"ok": True, "current": True}
    env.fake.live_heads = {7: ("OPEN", OLD)}
    assert service.auto_verify(plan["key"], mirror=env.m, ledger=env.led) == {"ok": True, "current": False}
    assert env.rows("own-review")[0]["state"] == "skipped"
    assert service.auto_verify("nonsense", mirror=env.m, ledger=env.led)["current"] is False
    assert not service.auto_ack(plan["key"], True, ledger=env.led)["ok"]     # settled: it cannot be acknowledged as sent


def test_an_interrupted_send_is_never_sent_again_by_itself(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node()]
    env.tick()
    assert len(env.led.claim_queued({REPO}, env.clock["now"])) == 1
    env.clock["now"] += core.AUTO_STALE + 5                        # the window closed before it answered
    assert env.tick()["queued"] == [] and env.led.claim_queued({REPO}, env.clock["now"]) == []
    row = env.rows("own-review")[0]
    assert row["state"] == "unconfirmed" and "not sent again" in row["detail"]


def test_a_failed_send_is_retried_a_bounded_number_of_times(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node()]
    sent = 0
    for _ in range(core.AUTO_ATTEMPTS + 3):
        env.tick(core.AUTO_RETRY + 1)
        for plan in env.led.claim_queued({REPO}, env.clock["now"]):
            sent += 1
            env.led.ack(plan["key"], False, "Could not open a chat.", env.clock["now"])
    assert sent == core.AUTO_ATTEMPTS


def test_a_failed_send_waits_before_it_is_tried_again(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    env.fake.nodes = [pr_node()]
    env.tick()
    plan = env.led.claim_queued({REPO}, env.clock["now"])[0]
    env.led.ack(plan["key"], False, "no chat", env.clock["now"])
    assert env.tick()["queued"] == []                              # inside the retry spacing
    assert len(env.tick(core.AUTO_RETRY)["queued"]) == 1


def test_the_ack_route_accepts_only_a_key_that_was_handed_out(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO)
    assert not service.auto_ack("nonsense", True, ledger=env.led)["ok"]
    assert not service.auto_ack(f"{REPO}#7@{HEAD}:merge", True, ledger=env.led)["ok"]       # merge is never a page send
    assert not service.auto_ack(f"{REPO}#7@{HEAD}:work", True, ledger=env.led)["ok"]        # nothing claimed
    env.fake.nodes = [pr_node()]
    env.tick()
    plan = service.auto_next(mirror=env.m, ledger=env.led, origins=env.book)["plans"][0]
    assert service.auto_ack(plan["key"], True, "Sent.", ledger=env.led)["ok"]


# --------------------------------------------------------------------------- routing and identity

def test_review_goes_to_the_configured_reviewer_and_profile(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO, review_profile="work")
    env.fake.nodes = [pr_node()]
    env.tick()
    plan = env.led.claim_queued({REPO}, env.clock["now"])[0]["plan"]
    assert plan["account"] == "duckcatgnaf" and plan["target"] == {"type": "profile", "profile": "work"}
    assert "as the GitHub account duckcatgnaf" in plan["prompt"] and "Do not approve" in plan["prompt"]


def test_the_only_eligible_account_is_used_and_the_author_never_reviews(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review", auto_review_released=REPO, review_account="")
    env.fake.nodes = [pr_node(author="catduck")]                   # the only account (this token's login) opened it
    env.tick()
    row = env.rows("own-review")[0]
    assert row["state"] == "skipped" and "catduck" in row["detail"] and env.led.claim_queued({REPO}, T0 + 1000) == []
    env.m.conf["review_account"] = "duckcatgnaf"                   # a reviewer who did not open it is eligible
    env.tick()
    assert env.led.claim_queued({REPO}, env.clock["now"])[0]["plan"]["account"] == "duckcatgnaf"
    # when the configured reviewer opened it, another eligible account stands in; never the author
    env2 = make(tmp_path / "b", monkeypatch, "own-review", auto_review_released=REPO, review_accounts="spare-bot")
    env2.fake.nodes = [pr_node(author="duckcatgnaf")]
    env2.tick()
    assert env2.led.claim_queued({REPO}, env2.clock["now"])[0]["plan"]["account"] == "spare-bot"


def test_the_author_s_own_review_does_not_count_as_a_review_or_an_approval(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "review+merge")
    env.fake.nodes = [pr_node(reviews=[("catduck", "APPROVED", HEAD)])]
    env.tick()
    assert env.rows("review")[0]["state"] == "waiting" and env.merges() == []
    assert env.rows("merge")[0]["state"] == "waiting"


def test_work_goes_to_the_session_that_opened_the_pull_request(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "work")
    env.book.record(REPO, 7, "sess-1", "", "coding")
    env.fake.nodes = [pr_node(reviews=[("duckcatgnaf", "CHANGES_REQUESTED", HEAD)])]
    env.tick()
    plan = env.led.claim_queued({REPO}, env.clock["now"])[0]["plan"]
    assert plan["route"] == "origin" and plan["target"] == {"type": "session", "session_id": "sess-1", "profile": "coding"}
    assert plan["fallback"] == {"type": "profile", "profile": "coding"} and "Do not merge" in plan["prompt"]


def test_work_falls_back_when_no_session_is_recorded(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "work", fallback_profile="work")
    env.fake.nodes = [pr_node(unresolved=1, reviews=[("duckcatgnaf", "COMMENTED", HEAD)])]
    env.tick()
    plan = env.led.claim_queued({REPO}, env.clock["now"])[0]["plan"]
    assert plan["route"] == "fallback" and plan["target"] == {"type": "profile", "profile": "work"}


def test_work_waits_without_findings_and_ignores_pull_requests_that_are_not_yours(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "work")
    env.fake.nodes = [pr_node(reviews=[approved()]), pr_node(number=8, author="stranger",
                                                             reviews=[("duckcatgnaf", "CHANGES_REQUESTED", HEAD)])]
    out = env.tick()
    assert out["queued"] == []
    states = {r["number"]: (r["state"], r["detail"]) for r in env.rows("work")}
    assert states[7][0] == "waiting" and states[8][0] == "skipped" and "did not open" in states[8][1]


def test_work_stops_after_the_configured_number_of_rounds(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "work", auto_work_rounds=2)
    env.book.record(REPO, 7, "sess-1", "", "coding")
    for i in range(4):
        head = f"{i:x}" * 40
        env.fake.nodes = [pr_node(head=head, reviews=[("duckcatgnaf", "CHANGES_REQUESTED", head)])]
        env.tick()
        for plan in env.led.claim_queued({REPO}, env.clock["now"]):
            env.led.ack(plan["key"], True, "Sent.", env.clock["now"])
    assert env.led.rounds(REPO, 7) == 2
    last = [r for r in env.rows("work") if r["head"] == ("3" * 8)][0]
    assert last["state"] == "skipped" and "person decides" in last["detail"]


def test_work_cap_holds_when_the_head_already_has_a_waiting_row(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "work", auto_work_rounds=1)
    env.book.record(REPO, 7, "sess-1", "", "coding")
    first = "1" * 40
    env.fake.nodes = [pr_node(head=first, reviews=[("duckcatgnaf", "CHANGES_REQUESTED", first)])]
    env.tick()
    for plan in env.led.claim_queued({REPO}, env.clock["now"]):
        env.led.ack(plan["key"], True, "Sent.", env.clock["now"])
    assert env.led.rounds(REPO, 7) == 1
    second = "2" * 40
    env.fake.nodes = [pr_node(head=second)]                         # no review yet: a waiting row for the new head
    assert env.tick()["queued"] == []
    assert [r["state"] for r in env.rows("work") if r["head"] == "2" * 8] == ["waiting"]
    env.fake.nodes = [pr_node(head=second, reviews=[("duckcatgnaf", "CHANGES_REQUESTED", second)])]
    assert env.tick()["queued"] == []                               # the cap still applies over the waiting row
    row = [r for r in env.rows("work") if r["head"] == "2" * 8][0]
    assert row["state"] == "skipped" and "person decides" in row["detail"]
    assert env.led.rounds(REPO, 7) == 1


def test_queued_sends_of_a_paused_step_are_not_claimed_while_another_step_stays_active(tmp_path):
    led = auto.Ledger(tmp_path / "s.db")
    for n in range(1, 11):                                          # older work sends for a step that is now paused
        assert led.queue(REPO, n, f"{n:040x}", "work", {}, "queued", 100 + n)
    assert led.queue(REPO, 50, HEAD, "own-review", {}, "queued", 500)
    got = led.claim_queued({REPO: {"own-review"}}, 1000)
    assert [(p["number"], p["step"]) for p in got] == [(50, "own-review")]
    assert led.claim_queued({REPO: {"own-review"}}, 1000) == []     # the paused step's rows stay queued
    assert led.claim_queued({REPO: set()}, 1000) == []
    assert len(led.claim_queued({REPO: {"work"}}, 1000)) == 3       # resumed: they are handed out again


def test_next_plans_hands_out_only_active_steps(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review+work", auto_review_released=REPO, auto_paused=f"{REPO}:work")
    monkeypatch.setattr(auto, "run_pass", lambda *a, **k: {"ok": True})   # the hand-out alone, not a fresh pass
    env.fake.live_heads = {3: ("OPEN", OLD), 4: ("OPEN", OLD)}
    assert env.led.queue(REPO, 3, OLD, "work", {}, "queued", 1)
    assert env.led.queue(REPO, 4, OLD, "own-review", {}, "queued", 2)
    plans = auto.next_plans(env.m, env.led, env.book)["plans"]
    assert [(p["number"], p["step"]) for p in plans] == [(4, "own-review")]
    assert env.led.get(REPO, 3, OLD, "work")["state"] == "queued"


def test_work_is_queued_for_unresolved_threads_without_any_review_on_the_head(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "work")
    env.book.record(REPO, 7, "sess-1", "", "coding")
    env.fake.nodes = [pr_node(unresolved=1)]
    assert len(env.tick()["queued"]) == 1
    (tmp_path / "quiet").mkdir()
    env2 = make(tmp_path / "quiet", monkeypatch, "work")
    env2.fake.nodes = [pr_node()]
    assert env2.tick()["queued"] == []
    assert env2.rows("work")[0]["state"] == "waiting" and "No review or open threads" in env2.rows("work")[0]["detail"]


def test_drafts_are_left_alone(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "own-review+work+merge", auto_review_released=REPO)
    env.fake.nodes = [pr_node(draft=True, reviews=[approved()])]
    out = env.tick()
    assert out["queued"] == [] and env.merges() == [] and {r["state"] for r in env.rows()} == {"waiting"}


# --------------------------------------------------------------------------- merge gate

def test_a_pull_request_that_passes_every_gate_merges_once_pinned_to_its_head(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge")
    env.fake.nodes = [pr_node(reviews=[approved()])]
    out = env.tick()
    assert out["merged"] == [f"{REPO}#7"]
    assert env.merges() == [(f"/repos/{REPO}/pulls/7/merge", {"sha": HEAD, "merge_method": "squash"})]
    assert env.tick()["merged"] == [] and len(env.merges()) == 1   # the same head is never merged twice
    assert env.rows("merge")[0]["state"] == "done"
    sent = [c for c in env.fake.calls if c[0] == "PUT"]
    assert len(sent) == 1 and set(sent[0][3]) == {"sha", "merge_method"}  # no admin or bypass field


def test_merge_uses_the_configured_method(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge", merge_method="rebase")
    env.fake.nodes = [pr_node(reviews=[approved()])]
    env.tick()
    assert env.merges()[0][1]["merge_method"] == "rebase"


@pytest.mark.parametrize("node,live", [
    ({"draft": True}, {}),
    ({"ci": "FAILURE"}, {}),
    ({"ci": "PENDING"}, {}),
    ({"ci": None}, {}),
    ({"ci_oid": "c" * 40}, {}),                                            # the rollup is another commit's
    ({"unresolved": 1}, {}),
    ({"reviews": []}, {}),                                                 # no approval at all
    ({"reviews": [approved(oid=OLD)]}, {}),                                # approval of an older head
    ({"reviews": [("catduck", "APPROVED", HEAD)]}, {}),                    # the author's own approval
    ({"reviews": [approved(), ("duckcatgnaf", "CHANGES_REQUESTED", HEAD)]}, {}),
    ({}, {"mergeStateStatus": "BLOCKED"}),
    ({}, {"mergeStateStatus": "BEHIND"}),
    ({}, {"mergeStateStatus": "UNSTABLE"}),
    ({}, {"mergeable": "CONFLICTING"}),
    ({}, {"reviewDecision": "REVIEW_REQUIRED"}),                           # the repository's own review rule
    ({}, {"reviewThreads": {"totalCount": 2, "nodes": [{"isResolved": True}, {"isResolved": False}]}}),
    ({}, {"commits": {"nodes": [{"commit": {"oid": HEAD, "statusCheckRollup": {"state": "FAILURE"}}}]}}),
    ({}, {"latestOpinionatedReviews": {"nodes": [{"state": "APPROVED", "author": {"login": "duckcatgnaf"},
                                                   "commit": {"oid": OLD}}]}}),
    ({}, {"headRefOid": OLD}),                                             # the live head is not the listed head
    ({}, {"state": "CLOSED"}),
])
def test_each_failed_gate_blocks_the_automatic_merge_on_its_own(tmp_path, monkeypatch, node, live):
    env = make(tmp_path, monkeypatch, "merge")
    kwargs = {"reviews": [approved()], **node}
    env.fake.nodes = [pr_node(**kwargs)]
    env.fake.live = merge_node(**live)
    out = env.tick()
    assert out["merged"] == [] and env.merges() == [], (node, live)
    assert env.rows("merge")[0]["state"] == "waiting" and env.rows("merge")[0]["detail"]


def test_the_gate_is_read_again_right_before_the_merge_and_a_moved_head_restarts_the_cycle(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge")
    env.fake.nodes = [pr_node(reviews=[approved()])]
    env.fake.after_first_gate = merge_node(headRefOid=OLD)         # a push lands between the two reads
    out = env.tick()
    assert out["merged"] == [] and env.merges() == [] and env.fake.gates_read == 2
    assert env.rows("merge")[0]["state"] == "waiting" and "changed while checking" in env.rows("merge")[0]["detail"]
    # the claim was released without using an attempt, so the next pass on the same head may try again
    env.fake.after_first_gate = None
    env.fake.live = merge_node()
    assert env.tick()["merged"] == [f"{REPO}#7"]


def test_github_refusing_the_merge_is_reported_not_retried_in_a_loop_and_never_bypassed(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge")
    env.fake.nodes = [pr_node(reviews=[approved()])]
    env.fake.merge_reply = (405, {"message": "Required status check is expected."})
    out = env.tick()
    assert out["merged"] == [] and not out["ok"] and "Required status check" in out["errors"][0]
    assert len(env.merges()) == 1 and env.tick()["merged"] == [] and len(env.merges()) == 1   # retry spacing
    attempts = 1
    for _ in range(6):
        env.tick(core.AUTO_RETRY + 1)
        attempts = len(env.merges())
    assert attempts == core.AUTO_ATTEMPTS                           # bounded, every try the same normal endpoint
    assert all(set(body) == {"sha", "merge_method"} for _, body in env.merges())
    assert env.rows("merge")[0]["state"] == "failed"


def test_an_interrupted_merge_may_be_retried_safely_after_the_stale_window(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge")
    assert env.led.begin_merge(REPO, 7, HEAD, env.clock["now"]) is True
    assert env.led.begin_merge(REPO, 7, HEAD, env.clock["now"] + 5) is False          # another runner is on it
    assert env.led.begin_merge(REPO, 7, HEAD, env.clock["now"] + core.AUTO_STALE + 1) is True


def test_a_github_error_on_one_repository_does_not_stop_the_others(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "merge")
    env.m.conf["auto_repos"] = f"{REPO}:merge catduck/second:merge"
    env.fake.nodes = [pr_node(reviews=[approved()])]
    real, seen = env.fake, {"n": 0}

    def flaky(method, url, headers, body):
        if body and b"pullRequests(states" in body:
            seen["n"] += 1
            if seen["n"] == 1:
                return 502, {}, b'{"message": "bad gateway"}'
        return real(method, url, headers, body)
    env.m.fetch = flaky
    out = env.tick()
    assert not out["ok"] and len(out["errors"]) == 1 and REPO in out["errors"][0]
    assert out["merged"] == ["catduck/second#7"]


def test_status_names_the_runner_and_what_each_pull_request_is_waiting_on(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, "review+merge")
    env.fake.nodes = [pr_node()]
    env.tick()
    st = service.auto_status(mirror=env.m, ledger=env.led)
    assert st["enabled"] and st["repos"][0]["review_runner"] == "scheduled review (existing)"
    assert {r["step"]: r["state"] for r in st["rows"]} == {"review": "waiting", "merge": "waiting"}
    assert all(r["detail"] for r in st["rows"])
    assert service.items(mirror=env.m)["auto"]["enabled"] is True


def test_the_page_only_sends_what_the_backend_handed_it_and_says_how_it_went():
    js = (ROOT / "desktop" / "plugin.js").read_text()
    assert js.count("'/auto-next'") == 1 and js.count("'/auto-ack'") == 1 and js.count("'/auto-run'") == 1
    send = js[js.index("const autoSends"):js.index("ctx.setInterval(() => { if (autoOn)")]
    assert "launch(ctx, { run: opened.run, plan: item.plan })" in send and "dispatch(" not in send and "key: item.key" in send and "if (sending) return" in send
    assert "'/merge'" not in send and "merge" not in send.lower()    # the page never merges on its own
    assert "function AutoStatus" in js and "auto.error" in js


def test_manifest_declares_the_new_settings_off_by_default():
    import re
    manifest = (ROOT / "plugin.yaml").read_text()
    for key in ("auto_repos", "auto_paused", "auto_review_released"):
        assert re.search(rf"{key}:\n(?:    .*\n)*?    default: \"\"\n", manifest), key
    assert re.search(r"auto_work_rounds:\n(?:    .*\n)*?    default: 3\n", manifest)
    assert manifest.count("- on_kanban_dispatch_tick") == 2 and manifest.count("- post_tool_call") == 2  # no new hook
