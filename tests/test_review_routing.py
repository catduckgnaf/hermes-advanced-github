"""Review account choice, safe dispatch planning, and routing agent work to the session that opened a pull request."""
import importlib.util
import json
import re
import sqlite3
import sys
from pathlib import Path

import pytest

core = sys.modules["advanced_github"].core
service = sys.modules["advanced_github"].service
ROOT = Path(__file__).resolve().parents[1]

# The same fake GitHub the mirror tests use (tests are loaded by path, so a sibling is not importable by name).
_spec = importlib.util.spec_from_file_location("advanced_github_fakes", Path(__file__).with_name("test_github.py"))
_fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fakes)
FakeGitHub, pr_node = _fakes.FakeGitHub, _fakes.pr_node


# This profile's setup: a dedicated reviewer configured as the default (the shipped default is empty).
CONF = {**core.DEFAULTS, "review_account": "duckcatgnaf"}


def mirror_with(tmp_path, monkeypatch, conf, prs=None, login="catduck"):
    """A polled mirror whose token login is ``login``, with the given settings and pull requests (mine, review)."""
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    fake = FakeGitHub()
    fake.login = login
    fake.mine, fake.review = (prs or ([], []))
    m = core.Mirror(tmp_path, fetch=fake, clock=lambda: 1_800_000_000.0, conf=dict(conf))
    m.poll()
    return m, core.Origins(tmp_path / "origins.db")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    fake = FakeGitHub()
    clock = {"now": 1_800_000_000.0}
    m = core.Mirror(tmp_path, fetch=fake, clock=lambda: clock["now"], conf=dict(CONF))
    book = core.Origins(tmp_path / "origins.db")
    fake.mine = [pr_node("catduck/app", 7, "Mine", author="catduck", ci="SUCCESS")]
    fake.owned = [pr_node("catduck/app", 9, "Theirs", author="someone")]
    fake.review = [pr_node("up/stream", 3, "Asked of me", author="other")]
    m.poll()
    yield m, book, clock
    m.close()


# --------------------------------------------------------------------------- account selector and default

def test_review_account_defaults_to_the_dedicated_account_and_offers_the_current_login(env):
    m, _, _ = env
    info = service._accounts(m)
    assert info["default"] == "duckcatgnaf"
    assert [(a["id"], a["kind"]) for a in info["accounts"]] == [("duckcatgnaf", "review"), ("catduck", "current")]


def test_review_without_an_account_uses_the_default(env):
    m, book, _ = env
    plan = service.review_plan("catduck/app", 7, mirror=m, origins=book)
    assert plan["ok"] and plan["account"] == "duckcatgnaf"
    assert "review procedure for duckcatgnaf" in plan["prompt"]


def test_review_as_the_current_account_is_allowed_and_says_so(env):
    m, book, _ = env
    plan = service.review_plan("up/stream", 3, account="CatDuck", mirror=m, origins=book)
    assert plan["ok"] and plan["account"] == "catduck"
    assert "check that it is catduck" in plan["prompt"]


def test_review_refuses_an_account_that_is_not_offered(env):
    m, book, _ = env
    out = service.review_plan("catduck/app", 7, account="somebody-else", mirror=m, origins=book)
    assert not out["ok"] and out["message"] == "Choose duckcatgnaf."  # only the eligible account is named


def test_the_default_reviewer_cannot_review_its_own_pull_request(tmp_path, monkeypatch):
    m, book = mirror_with(tmp_path, monkeypatch, CONF, ([pr_node("o/r", 1, "By the bot", author="duckcatgnaf")], []))
    asked = service.review_plan("o/r", 1, account="duckcatgnaf", mirror=m, origins=book)
    assert not asked["ok"] and "duckcatgnaf opened this pull request" in asked["message"]
    # without a request, the eligible alternate (this profile's login) stands in and the message says so
    plan = service.review_plan("o/r", 1, mirror=m, origins=book)
    assert plan["ok"] and plan["account"] == "catduck" and "duckcatgnaf opened it" in plan["message"]
    m.close()


def test_neither_account_can_review_its_own_pull_request(env):
    """The author is refused whichever account is chosen, the default review account or this profile's login."""
    m, book, _ = env
    out = service.review_plan("catduck/app", 7, account="catduck", mirror=m, origins=book)  # opened by catduck
    assert not out["ok"] and "catduck opened this pull request" in out["message"]
    assert not service.review_plan("catduck/app", 7, account="CATDUCK", mirror=m, origins=book)["ok"]
    # the refusal happens before the double-click guard, so it does not use up a later valid request
    assert service.review_plan("catduck/app", 7, mirror=m, origins=book)["ok"]  # default account is not the author
    # someone else's pull request can still be reviewed as the current login
    assert service.review_plan("up/stream", 3, account="catduck", mirror=m, origins=book)["ok"]


def test_review_account_setting_is_validated(env):
    m, _, _ = env
    assert core.DEFAULTS["review_account"] == "" and core.DEFAULTS["review_accounts"] == ""  # nothing hardcoded
    m.conf = {**core.DEFAULTS, "review_account": "not a login!"}
    assert core.review_account(m.conf) == ""
    m.conf = {**core.DEFAULTS, "review_account": "other-bot"}
    assert service._accounts(m)["default"] == "other-bot"


# --------------------------------------------------------------------------- safe dispatch

def test_planning_a_review_only_reads_github_and_never_carries_a_token(env):
    m, book, _ = env
    before = len(m.fetch.calls)
    plan = service.review_plan("catduck/app", 7, mirror=m, origins=book)
    new = m.fetch.calls[before:]
    assert [(c[0], c[1]) for c in new] == [("GET", "/repos/catduck/app/pulls/7")]  # one read of the live state, no write
    assert "t0ken" not in json.dumps(plan)
    assert plan["target"] == {"type": "profile", "profile": "coding"}
    for forbidden in ("approve", "merge", "request changes", "Never print, copy or write a token"):
        assert forbidden in plan["prompt"]
    assert set(plan) == {"ok", "kind", "account", "prompt", "target", "message", "head", "own_repo"}


def test_review_only_for_a_pull_request_the_page_lists(env):
    m, book, _ = env
    for repo, number in (("nobody/unknown", 1), ("catduck/app", 999), ("../x", 1), ("catduck/app", "abc"), (None, 1), ("catduck/app", 0)):
        assert not service.review_plan(repo, number, mirror=m, origins=book)["ok"]


def test_review_refuses_a_closed_pull_request(env):
    m, book, _ = env
    m.db.execute("UPDATE pr SET state='merged' WHERE key='catduck/app#7'")
    out = service.review_plan("catduck/app", 7, mirror=m, origins=book)
    assert not out["ok"] and "not open" in out["message"]


def test_a_double_click_is_refused_then_allowed_after_the_window(env):
    m, book, clock = env
    book_now = lambda: clock["now"]  # noqa: E731
    assert book.claim("review:x", now=book_now())
    assert not book.claim("review:x", now=book_now() + 5)
    assert book.claim("review:x", now=book_now() + core.DISPATCH_WINDOW + 1)
    assert book.claim("review:y", now=book_now())  # a different request is independent
    first = service.review_plan("catduck/app", 7, mirror=m, origins=book)
    again = service.review_plan("catduck/app", 7, mirror=m, origins=book)
    assert first["ok"] and not again["ok"] and "a moment ago" in again["message"]
    other_account = service.review_plan("catduck/app", 7, account="catduck", mirror=m, origins=book)
    assert not other_account["ok"] and "opened this pull request" in other_account["message"]  # author: refused
    # a different account is its own request, not blocked by the first one's double-click guard
    assert service.review_plan("up/stream", 3, mirror=m, origins=book)["ok"]
    assert service.review_plan("up/stream", 3, account="catduck", mirror=m, origins=book)["ok"]
    assert not service.review_plan("up/stream", 3, account="catduck", mirror=m, origins=book)["ok"]


def test_profile_settings_fall_back_when_invalid(env):
    m, book, _ = env
    m.conf = {**CONF, "review_profile": "../../etc", "fallback_profile": ""}
    assert core.profile_setting(m.conf, "review_profile") == "coding"
    assert core.profile_setting(m.conf, "fallback_profile") == "coding"
    assert service.review_plan("catduck/app", 7, mirror=m, origins=book)["target"]["profile"] == "coding"


# --------------------------------------------------------------------------- recording the originating session

def gh_create(url="https://github.com/catduck/app/pull/7"):
    return {"tool_name": "terminal", "args": {"command": "gh pr create --draft --body-file /tmp/pr.md"},
            "result": json.dumps({"output": url + "\n", "exit_code": 0})}


def test_record_origin_from_a_successful_gh_pr_create(tmp_path):
    book = core.Origins(tmp_path / "o.db")
    assert service.record_origin(**gh_create(), session_id="sess-1", conversation_id="conv-1", profile="coding", origins=book)
    assert book.lookup("catduck/app", 7) == {"session_id": "sess-1", "conversation_id": "conv-1", "profile": "coding"}


def test_first_session_keeps_the_pull_request(tmp_path):
    book = core.Origins(tmp_path / "o.db")
    assert service.record_origin(**gh_create(), session_id="first", profile="coding", origins=book)
    assert not service.record_origin(**gh_create(), session_id="second", profile="work", origins=book)
    assert book.lookup("catduck/app", 7)["session_id"] == "first"


@pytest.mark.parametrize("call", [
    {"tool_name": "terminal", "args": {"command": "gh pr view 7"}, "result": "https://github.com/catduck/app/pull/7"},
    {"tool_name": "terminal", "args": {"command": "echo gh pr create"}, "result": "https://github.com/catduck/app/pull/7"},
    {"tool_name": "terminal", "args": {"command": "gh pr create"}, "result": "a pull request for branch x already exists:\nhttps://github.com/catduck/app/pull/7"},
    {"tool_name": "terminal", "args": {"command": "gh pr create"}, "result": "failed", "error_type": "ToolError"},
    {"tool_name": "terminal", "args": {"command": "gh pr create"}, "result": "https://github.com/a/b/pull/1 https://github.com/c/d/pull/2"},
    {"tool_name": "terminal", "args": {"command": "gh pr create"}, "result": "no url printed"},
    {"tool_name": "read_file", "args": {"path": "/x"}, "result": "https://github.com/catduck/app/pull/7"},
    {"tool_name": "terminal", "args": None, "result": None},
])
def test_only_a_real_creation_is_recorded(tmp_path, call):
    book = core.Origins(tmp_path / "o.db")
    assert not service.record_origin(**call, session_id="s", profile="coding", origins=book)
    assert book.lookup("catduck/app", 7) is None


def test_gh_pr_create_pattern_does_not_backtrack_on_many_flags():
    import time
    flags = " ".join(f"--flag{i}" for i in range(24))
    started = time.monotonic()
    assert not core.GH_PR_CREATE_RE.search(f"gh {flags} pr list")
    assert time.monotonic() - started < 0.5
    assert core.GH_PR_CREATE_RE.search(f"gh {flags} pr create")
    assert core.GH_PR_CREATE_RE.search("FOO=1 gh -R a/b --repo=a/b pr create --draft")


def test_record_origin_rejects_unsafe_ids_and_never_raises(tmp_path):
    book = core.Origins(tmp_path / "o.db")
    assert not service.record_origin(**gh_create(), session_id="../../x", profile="coding", origins=book)
    assert not service.record_origin(**gh_create(), session_id="ok", profile="Bad Profile", origins=book)
    assert not service.record_origin(**gh_create(), session_id=None, profile="coding", origins=book)
    assert not service.record_origin(tool_name=object(), args=object(), result=object(), session_id="s", origins=book)


def test_record_origin_without_a_usable_file_does_not_raise(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("a file where the folder should be")
    book = core.Origins(blocked / "o.db")
    assert service.record_origin(**gh_create(), session_id="s", profile="coding", origins=book) is False
    assert book.lookup("catduck/app", 7) is None
    assert book.claim("anything") is True  # a broken file never blocks a request, it only drops the double-click guard


def test_stored_origin_holds_only_ids_and_a_profile(tmp_path):
    book = core.Origins(tmp_path / "o.db")
    service.record_origin(**gh_create(), session_id="sess-1", conversation_id="conv-1", profile="coding", origins=book)
    db = sqlite3.connect(book.path)
    cols = [r[1] for r in db.execute("PRAGMA table_info(origin)")]
    values = " ".join(str(v) for row in db.execute("SELECT * FROM origin") for v in row)
    db.close()
    assert cols == ["key", "session_id", "conversation_id", "profile", "created_at", "card_id", "board", "card_profile"]
    assert "gh pr create" not in values and "body-file" not in values


def test_origins_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "ORIGIN_KEEP", 3)
    book = core.Origins(tmp_path / "o.db")
    for n in range(1, 7):
        assert book.record("o/r", n, f"s{n}", "", "coding", now=float(n))
    assert [book.lookup("o/r", n) is not None for n in range(1, 7)] == [False, False, False, True, True, True]


# --------------------------------------------------------------------------- routing agent work

def test_agent_work_goes_to_the_session_that_opened_the_pull_request(env):
    m, book, _ = env
    book.record("catduck/app", 7, "sess-abc", "conv-1", "work")
    plan = service.agent_plan("catduck/app", 7, mirror=m, origins=book)
    assert plan["ok"] and plan["route"] == "origin"
    assert plan["target"] == {"type": "session", "session_id": "sess-abc", "profile": "work"}
    assert plan["fallback"] == {"type": "profile", "profile": "coding"}  # for when the session cannot be opened
    assert "catduck/app#7" in plan["prompt"] and "never rebase or force push" in plan["prompt"]
    assert "Do not merge" in plan["prompt"]


def test_agent_work_falls_back_to_coding_when_no_origin_is_recorded(env):
    m, book, _ = env
    plan = service.agent_plan("catduck/app", 7, mirror=m, origins=book)
    assert plan["ok"] and plan["route"] == "fallback"
    assert plan["target"] == {"type": "profile", "profile": "coding"}
    assert "coding" in plan["message"]


def test_fallback_profile_is_configurable_and_validated(env):
    m, book, _ = env
    m.conf = {**core.DEFAULTS, "fallback_profile": "work"}
    assert service.agent_plan("catduck/app", 7, mirror=m, origins=book)["target"]["profile"] == "work"
    book.claim("agent:x")  # unrelated claim
    m.conf = {**core.DEFAULTS, "fallback_profile": "Not Valid"}
    plan = service.agent_plan("catduck/app", 7, mirror=m, origins=core.Origins(book.path.with_name("two.db")))
    assert plan["target"]["profile"] == "coding"


def test_legacy_or_damaged_metadata_means_fallback_not_an_error(env, tmp_path):
    m, _, _ = env
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a database")
    plan = service.agent_plan("catduck/app", 7, mirror=m, origins=core.Origins(bad))
    assert plan["ok"] and plan["route"] == "fallback" and plan["target"]["profile"] == "coding"
    # a row written by an older or hand edited file with an unsafe id is ignored, not trusted
    odd = core.Origins(tmp_path / "odd.db")
    odd.record("catduck/app", 7, "fine", "", "coding")
    db = sqlite3.connect(odd.path)
    db.execute("UPDATE origin SET session_id='../../evil'")
    db.commit()
    db.close()
    assert odd.lookup("catduck/app", 7) is None
    plan = service.agent_plan("catduck/app", 7, mirror=m, origins=odd)
    assert plan["route"] == "fallback"


def test_agent_work_only_for_my_pull_requests_unless_hermes_opened_it(env):
    m, book, _ = env
    out = service.agent_plan("catduck/app", 9, mirror=m, origins=book)  # opened by someone else in my repo
    assert not out["ok"] and "did not open" in out["message"]
    out = service.agent_plan("up/stream", 3, mirror=m, origins=book)
    assert not out["ok"]
    book.record("catduck/app", 9, "sess-x", "", "coding")  # a session of mine did open it (for example from a fork)
    assert service.agent_plan("catduck/app", 9, mirror=m, origins=book)["route"] == "origin"


def test_agent_work_is_refused_for_unknown_or_closed_and_double_clicks(env):
    m, book, _ = env
    assert not service.agent_plan("nobody/unknown", 1, mirror=m, origins=book)["ok"]
    assert service.agent_plan("catduck/app", 7, mirror=m, origins=book)["ok"]
    again = service.agent_plan("catduck/app", 7, mirror=m, origins=book)
    assert not again["ok"] and "a moment ago" in again["message"]
    m.db.execute("UPDATE pr SET state='closed' WHERE key='catduck/app#7'")
    closed = service.agent_plan("catduck/app", 7, mirror=m, origins=core.Origins(book.path.with_name("fresh.db")))
    assert not closed["ok"] and "not open" in closed["message"]


def test_planning_agent_work_only_reads_github(env):
    m, book, _ = env
    before = len(m.fetch.calls)
    service.agent_plan("catduck/app", 7, mirror=m, origins=book)
    assert [(c[0], c[1]) for c in m.fetch.calls[before:]] == [("GET", "/repos/catduck/app/pulls/7")]  # read only


# --------------------------------------------------------------------------- wiring and the page

def test_items_offers_the_accounts_and_pr_identity(env):
    m, _, _ = env
    page = service.items(mirror=m)
    assert page["review"]["default"] == "duckcatgnaf"
    assert [a["id"] for a in page["review"]["accounts"]] == ["duckcatgnaf", "catduck"]


def test_the_hook_and_routes_are_wired():
    import advanced_github as plugin

    hooks = []

    class Ctx:
        def register_hook(self, name, fn):
            hooks.append((name, fn))

        def register_cli_command(self, **_):
            pass

    plugin.register(Ctx())
    assert ("post_tool_call", service.record_origin) in hooks
    api = (ROOT / "dashboard" / "plugin_api.py").read_text()
    assert '"/review-plan"' in api and '"/agent-plan"' in api
    manifest = (ROOT / "plugin.yaml").read_text()
    assert manifest.count("- post_tool_call") == 2
    for key, default in (("review_account", '""'), ("review_accounts", '""'), ("review_profile", "coding"),
                         ("fallback_profile", "coding")):
        assert re.search(rf"{key}:\n(?:    .*\n)*?    default: {default}\n", manifest), key


def test_the_page_sends_through_supported_apis_only():
    js = (ROOT / "desktop" / "plugin.js").read_text()
    # Review and Work on comments run detached: no chat opens, nothing navigates, the composer is never used
    for foreground in ("host.composer", "host.newChat(", "host.navigate(PATH"):
        assert foreground not in js.split("function PrActions")[0].split("// Review and agent work")[1], foreground
    assert js.count("host.openSession(") == 3 and "function openResult" in js  # result, local review and selected-item draft
    assert "host.requestProfile(" in js and "'/run-start'" in js
    assert "Work on comments" in js and "`Review as ${target}`" in js
    assert "className: 'agh-review-button'" in js
    assert ".agh-review-button{min-height:44px;" in js
    assert ".agh-actions{display:flex;flex-wrap:wrap;" in js
    for brittle in ("querySelector", "MutationObserver", "innerHTML", "dispatchEvent", "KeyboardEvent", "localStorage"):
        assert brittle not in js, brittle
    # the review account is chosen from what the backend offers, defaulting to its default
    assert "review?.default" in js
    assert "pr.author" in js.split("function PrActions")[1].split("const run")[0]  # the author's account is not offered
    # no credential is read or sent from the page
    assert not re.search(r"(?i)\b(token|authorization|ghp_|github_pat_)\b", js.split("const SETTINGS_KEY")[0].split("function PrActions")[1])


# --------------------------------------------------------------------------- merge (user invoked, gated, confirmed)

HEAD = "a" * 40


def merge_node(**over):
    node = {"state": "OPEN", "isDraft": False, "title": "Mine", "baseRefName": "main", "headRefOid": HEAD,
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "reviewDecision": "APPROVED",
            "author": {"login": "catduck"},
            "latestOpinionatedReviews": {"nodes": [{"state": "APPROVED", "author": {"login": "duckcatgnaf"},
                                                    "commit": {"oid": HEAD}}]},
            "reviewThreads": {"totalCount": 1, "nodes": [{"isResolved": True}]},
            "commits": {"nodes": [{"commit": {"oid": HEAD, "statusCheckRollup": {"state": "SUCCESS"}}}]}}
    node.update(over)
    return node


class MergeFake(FakeGitHub):
    """The mirror's fake GitHub plus the live merge query and the merge endpoint. Records every merge call."""

    def __init__(self):
        super().__init__()
        self.live = merge_node()
        self.merges = []
        self.merge_reply = (200, {"merged": True, "sha": "b" * 40})

    def __call__(self, method, url, headers, body):
        path = url[len(core.API):]
        if self.status:
            return super().__call__(method, url, headers, body)
        if path == "/graphql" and "mergeStateStatus" in json.loads(body)["query"]:
            self.calls.append((method, path, headers, None))
            return 200, {}, json.dumps({"data": {"repository": {"pullRequest": self.live}}}).encode()
        if method == "PUT" and path.endswith("/merge"):
            self.merges.append((path, json.loads(body)))
            self.calls.append((method, path, headers, json.loads(body)))
            return self.merge_reply[0], {}, json.dumps(self.merge_reply[1]).encode()
        return super().__call__(method, url, headers, body)


@pytest.fixture
def mrg(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    fake = MergeFake()
    m = core.Mirror(tmp_path, fetch=fake, clock=lambda: 1_800_000_000.0, conf=dict(core.DEFAULTS))
    fake.mine = [pr_node("catduck/app", 7, "Mine", author="catduck")]
    fake.owned = [pr_node("catduck/app", 9, "Theirs", author="someone")]
    fake.review = [pr_node("up/stream", 3, "Asked of me", author="other")]
    m.poll()
    yield fake, m, core.Origins(tmp_path / "o.db")
    m.close()


def merged(fake):
    return fake.merges


def test_merge_check_reports_every_gate_and_never_merges(mrg):
    fake, m, _ = mrg
    out = service.merge_check("catduck/app", 7, mirror=m)
    assert out["ok"] and out["can_merge"] and out["head"] == HEAD and out["method"] == "squash"
    assert [g["id"] for g in out["gates"]] == ["open", "ci", "approval", "fresh", "threads", "protection"]
    assert all(g["ok"] for g in out["gates"]) and merged(fake) == []


@pytest.mark.parametrize("change,gate", [
    ({"isDraft": True}, "open"),
    ({"state": "MERGED"}, "open"),
    ({"commits": {"nodes": [{"commit": {"oid": HEAD, "statusCheckRollup": {"state": "FAILURE"}}}]}}, "ci"),
    ({"commits": {"nodes": [{"commit": {"oid": HEAD, "statusCheckRollup": {"state": "PENDING"}}}]}}, "ci"),
    ({"commits": {"nodes": [{"commit": {"oid": HEAD, "statusCheckRollup": None}}]}}, "ci"),
    ({"commits": {"nodes": [{"commit": {"oid": "c" * 40, "statusCheckRollup": {"state": "SUCCESS"}}}]}}, "ci"),
    ({"reviewDecision": None}, "approval"),
    ({"reviewDecision": "REVIEW_REQUIRED"}, "approval"),
    ({"reviewDecision": "CHANGES_REQUESTED"}, "approval"),
    ({"reviewThreads": {"totalCount": 2, "nodes": [{"isResolved": True}, {"isResolved": False}]}}, "threads"),
    ({"reviewThreads": {"totalCount": 101, "nodes": [{"isResolved": True}] * 100}}, "threads"),
    ({"mergeStateStatus": "BLOCKED"}, "protection"),
    ({"mergeStateStatus": "BEHIND"}, "protection"),
    ({"mergeStateStatus": "UNSTABLE"}, "protection"),
    ({"mergeable": "CONFLICTING"}, "protection"),
    ({"mergeable": "UNKNOWN"}, "protection"),
])
def test_each_failed_gate_blocks_the_merge(mrg, change, gate):
    fake, m, book = mrg
    fake.live = merge_node(**change)
    check = service.merge_check("catduck/app", 7, mirror=m)
    assert check["ok"] and not check["can_merge"]
    assert [g["id"] for g in check["gates"] if not g["ok"]] == [gate] and check["message"].startswith("Not ready")
    out = service.merge_pr("catduck/app", 7, HEAD, True, mirror=m, origins=book)
    assert not out["ok"] and out["message"].startswith("Not merged") and merged(fake) == []


def test_merge_needs_the_confirmation_flag(mrg):
    fake, m, book = mrg
    for confirmed in (False, None, "true", 1, "yes"):
        out = service.merge_pr("catduck/app", 7, HEAD, confirmed, mirror=m, origins=book)
        assert not out["ok"] and "confirmation" in out["message"]
    assert merged(fake) == []
    assert service.merge_pr("catduck/app", 7, HEAD, mirror=m, origins=book)["ok"] is False  # default is unconfirmed


def test_confirmed_merge_goes_through_the_normal_endpoint_pinned_to_the_head(mrg):
    fake, m, book = mrg
    out = service.merge_pr("catduck/app", 7, HEAD, True, mirror=m, origins=book)
    assert out == {"ok": True, "message": "Merged."}
    assert merged(fake) == [("/repos/catduck/app/pulls/7/merge", {"sha": HEAD, "merge_method": "squash"})]
    assert m.pr_row("catduck/app", 7)["state"] == "merged"
    sent = [c for c in fake.calls if c[0] == "PUT" and c[1].endswith("/merge")]
    assert len(sent) == 1 and set(sent[0][3]) == {"sha", "merge_method"}  # no admin or bypass field


def test_merge_is_refused_when_the_head_moved_after_confirmation(mrg):
    fake, m, book = mrg
    fake.live = merge_node(headRefOid="d" * 40,
                           latestOpinionatedReviews={"nodes": [{"state": "APPROVED", "author": {"login": "duckcatgnaf"},
                                                                "commit": {"oid": "d" * 40}}]},
                           commits={"nodes": [{"commit": {"oid": "d" * 40, "statusCheckRollup": {"state": "SUCCESS"}}}]})
    out = service.merge_pr("catduck/app", 7, HEAD, True, mirror=m, origins=book)
    assert not out["ok"] and "changed after you confirmed" in out["message"] and merged(fake) == []


def test_merge_rejects_a_bad_head_and_unknown_or_foreign_pull_requests(mrg):
    fake, m, book = mrg
    for head in (None, "", "abc", "A" * 40, "g" * 40, "a" * 41):
        assert not service.merge_pr("catduck/app", 7, head, True, mirror=m, origins=book)["ok"]
    assert not service.merge_pr("nobody/unknown", 1, HEAD, True, mirror=m, origins=book)["ok"]
    out = service.merge_pr("up/stream", 3, HEAD, True, mirror=m, origins=book)  # only a review was asked of me
    assert not out["ok"] and "only for your pull requests" in out["message"]
    assert not service.merge_check("up/stream", 3, mirror=m)["ok"]
    assert merged(fake) == []


def test_a_pull_request_in_my_repository_can_be_merged_by_me(mrg):
    fake, m, book = mrg
    assert service.merge_pr("catduck/app", 9, HEAD, True, mirror=m, origins=book)["ok"]
    assert merged(fake)[0][0] == "/repos/catduck/app/pulls/9/merge"


def test_branch_protection_refusal_is_reported_not_bypassed(mrg):
    fake, m, book = mrg
    fake.merge_reply = (405, {"message": "Required status check is expected."})
    out = service.merge_pr("catduck/app", 7, HEAD, True, mirror=m, origins=book)
    assert not out["ok"] and "Required status check" in out["message"]
    assert len(merged(fake)) == 1  # one normal attempt, no retry with other settings
    assert m.pr_row("catduck/app", 7)["state"] == "open"
    fake.merge_reply = (200, {"merged": False, "message": "Not merged."})
    assert not service.merge_pr("catduck/app", 9, HEAD, True, mirror=m, origins=book)["ok"]


def test_merge_double_click_is_refused(mrg):
    fake, m, book = mrg
    assert service.merge_pr("catduck/app", 7, HEAD, True, mirror=m, origins=book)["ok"]
    fake.live = merge_node()
    m.db.execute("UPDATE pr SET state='open' WHERE key='catduck/app#7'")
    again = service.merge_pr("catduck/app", 7, HEAD, True, mirror=m, origins=book)
    assert not again["ok"] and "a moment ago" in again["message"] and len(merged(fake)) == 1


def test_merge_method_setting_is_validated(mrg):
    fake, m, book = mrg
    for given, used in (("rebase", "rebase"), ("MERGE", "merge"), ("force", "squash"), ("", "squash"), (None, "squash")):
        m.conf = {**core.DEFAULTS, "merge_method": given}
        assert service.merge_method(m.conf) == used


def test_github_errors_become_messages_not_exceptions(mrg):
    fake, m, book = mrg
    fake.status = 401
    assert not service.merge_check("catduck/app", 7, mirror=m)["ok"]
    assert not service.merge_pr("catduck/app", 7, HEAD, True, mirror=m, origins=book)["ok"]


def test_merge_is_reachable_only_from_the_confirmed_route_and_the_opt_in_pass():
    """The button needs the confirmed flag. The only other caller is the opt-in automation pass (``auto.py``), which
    does nothing for a repository that is not listed; review, agent planning and the hook never touch it."""
    src = {n: (ROOT / n).read_text() for n in ("core.py", "service.py", "auto.py", "dashboard/plugin_api.py", "__init__.py", "desktop/plugin.js")}
    callers = [n for n, t in src.items() if "merge_pr(" in t or ".merge(" in t]
    assert sorted(callers) == ["auto.py", "dashboard/plugin_api.py", "service.py"]  # core.py only defines merge()
    service_src = src["service.py"]
    for name in ("review_plan", "agent_plan", "record_origin"):
        body = service_src.split(f"def {name}(")[1].split("\ndef ")[0]
        assert "merge_pr" not in body and ".merge(" not in body, name
    assert "merge" not in src["__init__.py"]
    # the only write to a pull request is the normal merge endpoint, pinned to a head; no admin or auto-merge calls
    for text in src.values():
        for forbidden in ("--admin", "enablePullRequestAutoMerge", "enable_auto_merge", "enforce_admins", "bypass_pull_request"):
            assert forbidden not in text, forbidden
    assert src["core.py"].count('"PUT", f"/repos/{repo}/pulls/') == 1


def test_the_page_confirms_before_merging():
    js = (ROOT / "desktop" / "plugin.js").read_text()
    assert "ConfirmDialog" in js and "'/merge-check'" in js and "'/merge'" in js
    start = js.index("const startMerge")
    confirm = js.index("const confirmMerge")
    assert "'/merge-check'" in js[start:confirm] and "'/merge'" not in js[start:confirm].replace("'/merge-check'", "")
    assert js.count("'/merge'") == 1 and "confirmed: true" in js[confirm:confirm + 300]
    assert "head: merge.head" in js  # the exact head that was checked
    assert js.index("const confirmMerge") < js.index("onConfirm: confirmMerge") and "destructive: true" in js
    assert "'/merge'" not in js.split("function PrActions")[0].split("function runPlan")[0]


# --------------------------------------------------------------------------- live state: closed since the last poll

@pytest.mark.parametrize("live", ["closed"])
def test_review_and_agent_work_refuse_a_pull_request_closed_on_github_since_the_poll(env, live):
    m, book, _ = env
    assert m.pr_row("catduck/app", 7)["state"] == "open"  # the mirror still says open
    m.fetch.live["catduck/app#7"] = live
    review = service.review_plan("catduck/app", 7, mirror=m, origins=book)
    agent = service.agent_plan("catduck/app", 7, mirror=m, origins=book)
    for out in (review, agent):
        assert not out["ok"] and "no longer open on GitHub" in out["message"] and "prompt" not in out
    assert not service.merge_check("catduck/app", 7, mirror=m)["ok"]
    # a refusal must not use up the double-click guard: reopening on GitHub makes the next request work
    m.fetch.live["catduck/app#7"] = "open"
    assert service.review_plan("catduck/app", 7, mirror=m, origins=book)["ok"]
    assert service.agent_plan("catduck/app", 7, mirror=m, origins=book)["ok"]


@pytest.mark.parametrize("answer", ["", "draft", None])
def test_an_unconfirmed_live_state_fails_closed(env, answer):
    m, book, _ = env
    m.fetch.live["catduck/app#7"] = answer if answer is not None else ""  # empty or unknown state
    for out in (service.review_plan("catduck/app", 7, mirror=m, origins=book),
                service.agent_plan("catduck/app", 7, mirror=m, origins=book)):
        assert not out["ok"] and "Could not confirm on GitHub" in out["message"]


def test_a_failed_live_check_fails_closed_with_a_message_not_an_exception(env):
    m, book, _ = env
    m.fetch.status = 500  # GitHub errors on the live read
    for out in (service.review_plan("catduck/app", 7, mirror=m, origins=book),
                service.agent_plan("catduck/app", 7, mirror=m, origins=book),
                service.merge_check("catduck/app", 7, mirror=m)):
        assert not out["ok"] and "prompt" not in out and out["message"]
    m.fetch.status = 401
    assert not service.review_plan("catduck/app", 7, mirror=m, origins=book)["ok"]


def test_a_merged_pull_request_is_closed_for_planning(env):
    m, book, _ = env
    m.fetch.live["catduck/app#9"] = "closed"  # GitHub reports a merged pull request as closed
    assert not service.agent_plan("catduck/app", 9, mirror=m, origins=book)["ok"]
    assert not service.review_plan("catduck/app", 9, mirror=m, origins=book)["ok"]


# --------------------------------------------------------------------------- default reviewer per profile

def pull(author, repo="up/stream", n=3):
    return ([], [pr_node(repo, n, "Asked of me", author=author)])


def test_review_logins_are_parsed_validated_and_unique():
    conf = {**core.DEFAULTS, "review_account": "Second-Bot", "review_accounts": "alpha, beta  second-bot,bad login!,,gamma"}
    assert core.review_logins(conf)[:3] == ["Second-Bot", "alpha", "beta"]
    assert "second-bot" not in core.review_logins(conf)[1:]  # case-insensitive duplicate dropped
    assert core.review_logins({**core.DEFAULTS, "review_accounts": ["x", "y", "x", "../z"]}) == ["x", "y"]
    assert core.review_logins(core.DEFAULTS) == []
    assert len(core.review_logins({**core.DEFAULTS, "review_accounts": [f"u{i}" for i in range(20)]})) == 8


def test_multi_account_profile_uses_its_configured_default(tmp_path, monkeypatch):
    """Another person's setup: their own login plus a configured default reviewer. Nothing here names a person."""
    conf = {**core.DEFAULTS, "review_account": "second-bot", "review_accounts": "third-bot"}
    m, book = mirror_with(tmp_path, monkeypatch, conf, pull("outsider"), login="first-user")
    info = service._accounts(m)
    assert info["default"] == "second-bot"
    assert [a["id"] for a in info["accounts"]] == ["second-bot", "third-bot", "first-user"]
    plan = service.review_plan("up/stream", 3, mirror=m, origins=book)
    assert plan["ok"] and plan["account"] == "second-bot"  # no request: the configured default
    m.close()


def test_per_pull_request_override(tmp_path, monkeypatch):
    conf = {**core.DEFAULTS, "review_account": "second-bot", "review_accounts": "third-bot"}
    m, book = mirror_with(tmp_path, monkeypatch, conf, pull("outsider"), login="first-user")
    other = service.review_plan("up/stream", 3, account="Third-Bot", mirror=m, origins=book)
    assert other["ok"] and other["account"] == "third-bot" and other["prompt"].count("third-bot") >= 1
    own = service.review_plan("up/stream", 3, account="first-user", mirror=m, origins=book)
    assert own["ok"] and "check that it is first-user" in own["prompt"]
    unknown = service.review_plan("up/stream", 3, account="not-configured", mirror=m, origins=book)
    assert not unknown["ok"] and "Choose" in unknown["message"] and "not-configured" not in unknown["message"].split("Choose")[1]
    # the override is for that request only: the default is unchanged for the next pull request
    assert service._accounts(m)["default"] == "second-bot"
    m.close()


def test_single_account_is_used_automatically(tmp_path, monkeypatch):
    m, book = mirror_with(tmp_path, monkeypatch, core.DEFAULTS, pull("outsider"), login="only-user")
    info = service._accounts(m)
    assert info["default"] == "" and [a["id"] for a in info["accounts"]] == ["only-user"]
    plan = service.review_plan("up/stream", 3, mirror=m, origins=book)
    assert plan["ok"] and plan["account"] == "only-user"
    m.close()


def test_a_single_account_that_opened_the_pull_request_leaves_review_unavailable(tmp_path, monkeypatch):
    m, book = mirror_with(tmp_path, monkeypatch, core.DEFAULTS, ([pr_node("o/r", 1, "Mine", author="only-user")], []),
                          login="only-user")
    out = service.review_plan("o/r", 1, mirror=m, origins=book)
    assert not out["ok"] and "only-user" in out["message"] and "review_accounts" in out["message"]  # says what to add
    assert "prompt" not in out
    m.close()


def test_default_that_authored_the_pull_request_falls_to_an_eligible_alternate(tmp_path, monkeypatch):
    conf = {**core.DEFAULTS, "review_account": "second-bot", "review_accounts": "third-bot"}
    m, book = mirror_with(tmp_path, monkeypatch, conf, ([pr_node("o/r", 1, "By the default", author="second-bot")], []),
                          login="first-user")
    plan = service.review_plan("o/r", 1, mirror=m, origins=book)
    assert plan["ok"] and plan["account"] == "third-bot" and "second-bot opened it" in plan["message"]
    assert not service.review_plan("o/r", 1, account="second-bot", mirror=m, origins=book)["ok"]  # never the author
    m.close()


def test_every_account_having_authored_it_explains_why_review_is_unavailable(tmp_path, monkeypatch):
    conf = {**core.DEFAULTS, "review_account": "second-bot"}
    m, book = mirror_with(tmp_path, monkeypatch, conf, ([pr_node("o/r", 1, "Mine", author="first-user")], []),
                          login="first-user")
    # first-user authored it and is the only token login; second-bot is configured, so it is still eligible here
    assert service.review_plan("o/r", 1, mirror=m, origins=book)["account"] == "second-bot"
    m.conf = {**core.DEFAULTS, "review_account": "first-user"}
    out = service.review_plan("o/r", 1, mirror=m, origins=core.Origins(tmp_path / "other.db"))
    assert not out["ok"] and "opened it or is not available" in out["message"]
    m.close()


def test_several_eligible_accounts_and_no_default_asks_you_to_choose(tmp_path, monkeypatch):
    conf = {**core.DEFAULTS, "review_accounts": "alpha, beta"}
    m, book = mirror_with(tmp_path, monkeypatch, conf, pull("outsider"), login="gamma")
    out = service.review_plan("up/stream", 3, mirror=m, origins=book)
    assert not out["ok"] and out["message"] == "Choose alpha or beta or gamma."
    assert service.review_plan("up/stream", 3, account="beta", mirror=m, origins=book)["account"] == "beta"
    m.close()


def test_choices_come_only_from_settings_and_the_token_login_and_carry_no_credential(tmp_path, monkeypatch):
    conf = {**core.DEFAULTS, "review_account": "second-bot"}
    m, book = mirror_with(tmp_path, monkeypatch, conf, pull("outsider"), login="first-user")
    page = json.dumps(service.items(mirror=m)["review"])
    assert "t0ken" not in page and "ghp_" not in page and "github_pat_" not in page
    assert set(json.loads(page)) == {"default", "accounts", "modes"}
    assert all(set(a) == {"id", "kind", "label"} for a in json.loads(page)["accounts"])
    # the choice logic never reads a credential or a file
    src = (ROOT / "service.py").read_text().split("def _accounts")[1].split("def review_plan")[0]
    for forbidden in ("get_secret", "environ", "GITHUB_TOKEN", "open(", "read_text", "bw "):
        assert forbidden not in src, forbidden
    m.close()


def test_the_review_button_picks_its_account_the_same_way_as_the_server():
    js = (ROOT / "desktop" / "plugin.js").read_text()
    assert "function reviewChoices" in js and "function defaultReviewer" in js
    assert "'Review as…'" in js and "'As…'" not in js and "...(asked ? { account: asked } : {})" in js  # the override is sent only when chosen
    assert "localStorage" not in js and "sessionStorage" not in js          # nothing about accounts kept in the browser
    assert "ctx.storage" not in js.split("function PrActions")[1].split("function PullRequest")[0]
