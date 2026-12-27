"""A GitHub answer that is incomplete must never replace what is mirrored or open the Merge gate."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

core = sys.modules["advanced_github"].core
service = sys.modules["advanced_github"].service

_spec = importlib.util.spec_from_file_location("advanced_github_partial_fakes",
                                               Path(__file__).with_name("test_review_routing.py"))
_fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fakes)
MergeFake, merge_node = _fakes.MergeFake, _fakes.merge_node

_spec = importlib.util.spec_from_file_location("advanced_github_partial_nodes", Path(__file__).with_name("test_github.py"))
_nodes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_nodes)
pr_node, note = _nodes.pr_node, _nodes.note

LIMIT = {"type": "RESOURCE_LIMITS_EXCEEDED", "message": "Resource limits for this query exceeded."}


class SizedFake(MergeFake):
    """Searches answered a page at a time, and refused like GitHub when one request asks for too many."""

    def __init__(self):
        super().__init__()
        self.capacity = None    # pull requests one request can ask for before GitHub cuts the answer short
        self.status_502 = False
        self.asked = []

    def __call__(self, method, url, headers, body):
        if not url.endswith("/graphql") or "fragment P" not in json.loads(body)["query"]:
            return super().__call__(method, url, headers, body)
        payload = json.loads(body)
        query, variables = payload["query"], payload["variables"]
        sizes = {}
        for label in ("mine", "review", "owned"):
            marker = f"{label}: search(query: $q_{label}, type: ISSUE, first: "
            if marker in query:
                sizes[label] = int(query.split(marker)[1].split(",")[0].split(")")[0])
        aliases = [k[1:] for k in variables if k.startswith("o")]
        total = sum(sizes.values()) + len(aliases)
        self.asked.append(total)
        over = self.capacity is not None and total > self.capacity
        if over and self.status_502:
            return 502, {}, b"<html>502 Bad Gateway</html>"
        data, errors = {}, []
        for label, size in sizes.items():
            rows = {"mine": self.mine, "review": self.review, "owned": self.owned}[label]
            start = int(variables.get(f"c_{label}") or 0)
            page = rows[start:start + size]
            more = start + size < len(rows)
            data[label] = {"pageInfo": {"hasNextPage": more, "endCursor": str(start + size) if more else None},
                           "nodes": [None] * len(page) if over else page}
        for i in aliases:
            key = f"{variables['o' + i]}/{variables['n' + i]}#{variables['p' + i]}"
            found = None if over else self.prs.get(key)
            data[f"t{i}"] = {"pullRequest": found}
            if not over and found is None:
                errors.append({"type": "NOT_FOUND", "message": f"Could not resolve {key}."})
        if over:
            errors.append(LIMIT)
        return 200, {}, json.dumps({"data": data, **({"errors": errors} if errors else {})}).encode()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    fake = SizedFake()
    clock = {"now": 1_800_000_000.0}
    m = core.Mirror(tmp_path, fetch=fake, clock=lambda: clock["now"], conf=dict(core.DEFAULTS))
    yield fake, m, clock
    m.close()


def mine(count):
    return [pr_node("catduck/app", n, f"PR {n}", author="catduck") for n in range(1, count + 1)]


def mirrored(m):
    return m.db.execute("SELECT COUNT(*) FROM pr").fetchone()[0]


def test_a_cut_short_answer_keeps_the_mirror_and_says_so(env):
    fake, m, clock = env
    fake.mine = mine(3)
    m.poll()
    assert mirrored(m) == 3
    fake.capacity = 0    # even the smallest request is cut short
    clock["now"] += 600
    with pytest.raises(core.GitHubError):
        m.poll(force=True)
    assert mirrored(m) == 3
    assert "Resource limits" in m.status()["error"]


@pytest.mark.parametrize("status_502", [False, True])
def test_too_large_a_request_is_asked_again_in_smaller_pages(env, status_502):
    fake, m, _ = env
    fake.mine = mine(60)
    fake.capacity, fake.status_502 = 16, status_502
    m.poll()
    assert mirrored(m) == 50    # the same newest fifty per search as before
    assert m.status()["error"] is None
    assert max(fake.asked) <= 60 and fake.asked[-1] <= 16


def test_a_pull_request_that_is_gone_does_not_stop_the_others(env):
    fake, m, _ = env
    fake.notes = [note(1, "other/repo", "PullRequest", "Gone", number=5),
                  note(2, "other/repo", "PullRequest", "Here", number=6)]
    fake.prs = {"other/repo#6": pr_node("other/repo", 6, "Here")}
    m.poll()
    assert m.pr_row("other/repo", 6) and not m.pr_row("other/repo", 5)
    assert m.status()["error"] is None


def test_an_approval_without_write_access_does_not_open_the_merge_gate(env):
    fake, m, _ = env
    head = _fakes.HEAD
    stranger = {"state": "APPROVED", "author": {"login": "passer-by"}, "commit": {"oid": head}, "writer": False}

    class Writers(MergeFake):
        def __call__(self, method, url, headers, body):
            status, rh, raw = super().__call__(method, url, headers, body)
            if url.endswith("/graphql") and "writersOnly: true" in json.loads(body)["query"]:
                out = json.loads(raw)
                reviews = out["data"]["repository"]["pullRequest"]["latestOpinionatedReviews"]
                reviews["nodes"] = [r for r in reviews["nodes"] if r.get("writer", True)]
                raw = json.dumps(out).encode()
            return status, rh, raw

    m.fetch = Writers()
    m.fetch.live = merge_node(latestOpinionatedReviews={"nodes": [stranger]})
    gate = m.merge_gate("catduck/app", 7)
    assert not gate["ok"]
    assert [g["id"] for g in gate["gates"] if not g["ok"]] == ["fresh"]


@pytest.mark.parametrize("threads", [None, {}, {"nodes": []}])
def test_review_threads_that_were_not_answered_close_the_merge_gate(env, threads):
    fake, m, _ = env
    fake.live = merge_node(reviewThreads=threads)
    gate = m.merge_gate("catduck/app", 7)
    assert not gate["ok"]
    assert [g["id"] for g in gate["gates"] if not g["ok"]] == ["threads"]
