"""Optional per repository automation: auto review, auto work on comments, gated auto merge. Everything is off until
a repository is listed in ``auto_repos``.

One runner, never two. ``review`` does not start a review: the scheduled review that already covers the repository is
the runner, and this only watches whether the current head has a review from someone other than the author.
``own-review`` makes this plugin the runner; it is refused for a repository until the owner lists it in
``auto_review_released``, which says the scheduled path no longer covers it. The plugin cannot change that
automation; the owner does, and switches both settings together.

Every action is a row in the ledger (``origins.db``) keyed by repository, pull request, head and step, claimed
atomically, so a repeated pass, a restart, a second window or an overlapping run never acts twice on a head. A new head
is a new key, so a new head starts a fresh cycle and nothing is carried over. Review and work are sent by the Desktop
page (the only place a chat can be opened); an interrupted send is marked ``unconfirmed`` and is not sent again by
itself. Merge runs here, after re-reading the gate live, through the same head pinned normal merge as the button.
The plugin never holds or sends a reviewer credential and never calls an admin or GitHub auto merge endpoint.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Optional

from . import core

TERMINAL = ("done", "unconfirmed")
CHANGES = BLOCKING = "CHANGES_REQUESTED"
REVIEW_STATES = ("APPROVED", "CHANGES_REQUESTED", "COMMENTED")
AGENT_STEPS = ("own-review", "work")


def key_of(repo: str, number: int, head: str, step: str) -> str:
    return f"{repo.lower()}#{int(number)}@{head}:{step}"


class Ledger:
    """What automation did for each repository, pull request, head and step. Lives in ``origins.db`` (kept, not a
    cache). Holds repository, number, head, step, state, a short reason and, for a queued send, the prompt and
    target: no token, command or output."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else core.origins_path()

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        db.execute("CREATE TABLE IF NOT EXISTS auto(key TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, "
                   "head TEXT NOT NULL, step TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, "
                   "at REAL NOT NULL, detail TEXT NOT NULL DEFAULT '', plan TEXT NOT NULL DEFAULT '')")
        return db

    def _txn(self, fn):
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                out = fn(db)
                db.execute("COMMIT")
                return out
            except BaseException:
                db.execute("ROLLBACK")
                raise

    @staticmethod
    def _row(db, key):
        return db.execute("SELECT state, attempts, at, plan FROM auto WHERE key=?", (key,)).fetchone()

    def get(self, repo: str, number: int, head: str, step: str) -> Optional[dict]:
        with closing(self._open()) as db:
            r = db.execute("SELECT state, attempts, at, detail FROM auto WHERE key=?",
                           (key_of(repo, number, head, step),)).fetchone()
        return {"state": r[0], "attempts": r[1], "at": r[2], "detail": r[3]} if r else None

    def settle(self, repo, number, head, step, state, detail, now) -> bool:
        """Record ``waiting``, ``skipped`` or ``done`` for a step. Never overwrites a finished, queued or in flight
        row (so it cannot reopen a head that was already handled). ``False`` when it did not write."""
        key = key_of(repo, number, head, step)

        def go(db):
            row = self._row(db, key)
            if row:
                if row[0] in TERMINAL or row[0] == "claimed":
                    return False
                if row[0] == "queued" and state != "done":
                    return False
                if row[0] == "failed" and state != "done":  # a failure keeps its retry spacing and attempt count
                    return False
            db.execute("INSERT INTO auto(key, repo, number, head, step, state, attempts, at, detail) "
                       "VALUES(?,?,?,?,?,?,0,?,?) ON CONFLICT(key) DO UPDATE SET state=excluded.state, "
                       "detail=excluded.detail, at=excluded.at, plan=''", (key, repo.lower(), int(number), head, step,
                                                                           state, now, detail[:300]))
            return True
        return self._txn(go)

    def queue(self, repo, number, head, step, plan: dict, detail: str, now) -> bool:
        """Queue one send for the page. ``True`` only when this call queued it: a row that is queued, in flight,
        finished or out of attempts, or failed less than ``AUTO_RETRY`` seconds ago, is left alone."""
        key = key_of(repo, number, head, step)

        def go(db):
            row = self._row(db, key)
            if row:
                if row[0] in ("queued", "claimed") or row[0] in TERMINAL:
                    return False
                if row[0] == "failed" and (row[1] >= core.AUTO_ATTEMPTS or now - row[2] < core.AUTO_RETRY):
                    return False
            attempts = row[1] if row else 0
            db.execute("INSERT INTO auto(key, repo, number, head, step, state, attempts, at, detail, plan) "
                       "VALUES(?,?,?,?,?,'queued',?,?,?,?) ON CONFLICT(key) DO UPDATE SET state='queued', at=excluded.at, "
                       "detail=excluded.detail, plan=excluded.plan",
                       (key, repo.lower(), int(number), head, step, attempts, now, detail[:300], json.dumps(plan)))
            return True
        return self._txn(go)

    def claim_queued(self, repos, now, limit: int = 3) -> list:
        """Hand queued sends to one caller. ``repos`` is a set of repositories (every step) or a mapping of repository
        to the steps that are active for it. In flight longer than ``AUTO_STALE`` becomes ``unconfirmed``: the prompt
        may or may not have been sent, so it is not sent again by itself. Each returned row is now ``claimed``."""
        def go(db):
            db.execute("UPDATE auto SET state='unconfirmed', detail='Interrupted before it was confirmed; not sent "
                       "again automatically. Use the button if it is still needed.' WHERE state='claimed' AND ? - at >= ? "
                       "AND step IN ('own-review','work')", (now, core.AUTO_STALE))
            # Filter by repository and step in the query itself: queued rows of paused or removed repositories, and of
            # a paused step in a repository that stays active, remain queued, so a limit applied before the filter
            # would let them fill every selection and starve active ones. A plain set of repositories means every step.
            allowed = {r: (set(v) if v is not None else None) for r, v in
                       (repos.items() if isinstance(repos, dict) else ((r, None) for r in repos))}
            clauses, args = [], []
            for name in sorted(allowed):
                steps = allowed[name]
                if steps is None:
                    clauses.append("repo=?")
                    args.append(name)
                elif steps:
                    names = sorted(steps)
                    clauses.append(f"(repo=? AND step IN ({','.join('?' * len(names))}))")
                    args += [name, *names]
            rows = db.execute("SELECT key, repo, number, head, step, plan FROM auto WHERE state='queued' "
                              f"AND ({' OR '.join(clauses)}) ORDER BY at LIMIT ?",
                              (*args, limit * 4)).fetchall() if clauses else []
            out = []
            for key, repo, number, head, step, plan in rows:
                if len(out) >= limit:
                    continue
                db.execute("UPDATE auto SET state='claimed', at=?, attempts=attempts+1 WHERE key=? AND state='queued'",
                           (now, key))
                try:
                    out.append({"key": key, "repo": repo, "number": number, "head": head, "step": step,
                                "plan": json.loads(plan)})
                except ValueError:
                    db.execute("UPDATE auto SET state='failed', detail='Unreadable plan.' WHERE key=?", (key,))
            return out
        return self._txn(go)

    def claimed(self, key: str) -> Optional[dict]:
        """The repository, number and head of a send that is claimed right now, else ``None``."""
        with closing(self._open()) as db:
            row = db.execute("SELECT repo, number, head FROM auto WHERE key=? AND state='claimed'", (key,)).fetchone()
        return {"repo": row[0], "number": row[1], "head": row[2]} if row else None

    def settle_claimed(self, key: str, state: str, detail: str, now) -> bool:
        """End a claimed send without sending it (``skipped``). Only a claimed row changes."""
        def go(db):
            row = self._row(db, key)
            if not row or row[0] != "claimed":
                return False
            db.execute("UPDATE auto SET state=?, at=?, detail=?, plan='' WHERE key=?", (state, now, detail[:300], key))
            return True
        return self._txn(go)

    def release(self, key: str, detail: str, now) -> bool:
        """Give a claimed send back to the queue, unsent and not counted as an attempt."""
        def go(db):
            row = self._row(db, key)
            if not row or row[0] != "claimed":
                return False
            db.execute("UPDATE auto SET state='queued', at=?, detail=?, attempts=MAX(attempts-1, 0) WHERE key=?",
                       (now, detail[:300], key))
            return True
        return self._txn(go)

    def ack(self, key: str, ok: bool, detail: str, now) -> bool:
        """The page reports how a send went. Only a claimed row can be settled, once."""
        def go(db):
            row = self._row(db, key)
            if not row or row[0] != "claimed":
                return False
            db.execute("UPDATE auto SET state=?, at=?, detail=?, plan='' WHERE key=?",
                       ("done" if ok else "failed", now, (detail or "")[:300], key))
            return True
        return self._txn(go)

    def begin_merge(self, repo, number, head, now) -> bool:
        """Claim the merge of this head. A merge is retried safely (GitHub refuses a second merge pinned to the
        same head), so an interrupted claim older than ``AUTO_STALE`` may be taken again."""
        key = key_of(repo, number, head, "merge")

        def go(db):
            row = self._row(db, key)
            if row:
                if row[0] in TERMINAL or (row[0] == "claimed" and now - row[2] < core.AUTO_STALE):
                    return False
                if row[0] == "failed" and (row[1] >= core.AUTO_ATTEMPTS or now - row[2] < core.AUTO_RETRY):
                    return False
            db.execute("INSERT INTO auto(key, repo, number, head, step, state, attempts, at, detail) "
                       "VALUES(?,?,?,?,'merge','claimed',0,?, 'Merging.') ON CONFLICT(key) DO UPDATE SET "
                       "state='claimed', at=excluded.at, detail='Merging.'", (key, repo.lower(), int(number), head, now))
            return True
        return self._txn(go)

    def finish_merge(self, repo, number, head, state, detail, now) -> None:
        key = key_of(repo, number, head, "merge")
        bump = 1 if state == "failed" else 0
        self._txn(lambda db: db.execute("UPDATE auto SET state=?, attempts=attempts+?, at=?, detail=? WHERE key=?",
                                        (state, bump, now, detail[:300], key)))

    def supersede(self, repo: str, open_heads: dict, now) -> None:
        """Queued sends for a head that moved on, or a pull request that closed, are dropped. Old rows expire."""
        def go(db):
            db.execute("UPDATE auto SET state='unconfirmed', detail='Interrupted before it was confirmed; not sent "
                       "again automatically. Use the button if it is still needed.' WHERE state='claimed' AND ? - at >= ? "
                       "AND step IN ('own-review','work')", (now, core.AUTO_STALE))
            for key, number, head in db.execute("SELECT key, number, head FROM auto WHERE repo=? AND state='queued'",
                                                (repo.lower(),)).fetchall():
                if open_heads.get(number) != head:
                    db.execute("UPDATE auto SET state='skipped', at=?, detail=? WHERE key=?",
                               (now, "The head changed or the pull request closed before this was sent.", key))
            db.execute("DELETE FROM auto WHERE at < ?", (now - core.AUTO_KEEP,))
        self._txn(go)

    def rounds(self, repo: str, number: int) -> int:
        """Work on comments sent for this pull request across all heads (the loop guard)."""
        with closing(self._open()) as db:
            return db.execute("SELECT COUNT(*) FROM auto WHERE repo=? AND number=? AND step='work' AND state IN "
                              "('queued','claimed','done','unconfirmed')", (repo.lower(), int(number))).fetchone()[0]

    def rows(self, repos: set, limit: int = 200) -> list:
        with closing(self._open()) as db:
            found = db.execute("SELECT repo, number, head, step, state, attempts, at, detail FROM auto ORDER BY at DESC "
                               "LIMIT ?", (limit * 3,)).fetchall()
        return [{"repo": r[0], "number": r[1], "head": r[2][:8], "step": r[3], "state": r[4], "attempts": r[5],
                 "at": r[6], "detail": r[7]} for r in found if r[0] in repos][:limit]


# --------------------------------------------------------------------------- reading a pull request

def _latest_by_account(reviews: list, head: str) -> dict:
    """The last review state each account left on exactly this head (reviews arrive oldest first)."""
    out: dict = {}
    for r in reviews:
        who = str(((r or {}).get("author") or {}).get("login") or "").lower()
        if who and (r.get("commit") or {}).get("oid") == head and r.get("state") in REVIEW_STATES:
            if r["state"] == "COMMENTED" and out.get(who) in ("APPROVED", CHANGES):  # a comment changes no verdict
                continue
            out[who] = r["state"]
    return out


def read_pr(node: dict) -> dict:
    head = str(node.get("headRefOid") or "")
    author = str((node.get("author") or {}).get("login") or "")
    commit = ((((node.get("commits") or {}).get("nodes")) or [{}])[-1] or {}).get("commit") or {}
    rollup = (commit.get("statusCheckRollup") or {}).get("state") or ""
    threads = node.get("reviewThreads") or {}
    return {"number": int(node.get("number") or 0), "title": str(node.get("title") or "")[:200], "head": head,
            "author": author, "draft": bool(node.get("isDraft")),
            "ci": rollup if commit.get("oid") == head else "",
            "unresolved": sum(1 for t in (threads.get("nodes") or []) if not (t or {}).get("isResolved")),
            "threads_ok": int(threads.get("totalCount") or 0) <= 100,
            "reviews": {w: s for w, s in _latest_by_account(((node.get("reviews") or {}).get("nodes")) or [], head).items()
                        if w != author.lower()}}


# --------------------------------------------------------------------------- one pass

def run_pass(m: core.Mirror, ledger: Optional[Ledger] = None, origins: Optional[core.Origins] = None,
             force: bool = False) -> dict:
    """Read each opted-in repository's open pull requests and do, at most once per head and step, what its
    settings allow. Returns ``{"ok", "ran", "merged", "queued", "errors"}``. Nothing happens for a repository that
    is not listed, a step that is not enabled or one that is paused. Never raises for a GitHub error."""
    cfg = core.auto_config(m.conf)
    if not cfg:
        return {"ok": True, "ran": False, "merged": [], "queued": [], "errors": []}
    now = m.clock()
    m.db.execute("BEGIN IMMEDIATE")
    try:
        if not force and now - m._f("auto_at") < core.AUTO_EVERY:
            m.db.execute("COMMIT")
            return {"ok": True, "ran": False, "merged": [], "queued": [], "errors": []}
        m.set_meta(auto_at=now)
        m.db.execute("COMMIT")
    except BaseException:
        m.db.execute("ROLLBACK")
        raise
    led, book = ledger or Ledger(), origins or core.Origins()
    out = {"ok": True, "ran": True, "merged": [], "queued": [], "errors": []}
    for entry in cfg.values():
        steps = core.auto_active(entry)
        if not steps:
            continue
        repo = entry["repo"]
        owner, name = repo.split("/", 1)
        try:
            nodes, complete = _open_prs(m, owner, name)
        except core.GitHubError as exc:
            out["errors"].append(f"{repo}: {exc}")
            continue
        prs = [read_pr(n) for n in nodes if n]
        if complete:
            led.supersede(repo, {p["number"]: p["head"] for p in prs}, now)
        else:  # a pull request that was not read is not a closed one: leave its queued sends alone
            out["errors"].append(f"{repo}: only the {len(prs)} most recently updated open pull requests were read; "
                                 "the rest get no automation this pass")
        for pr in prs:
            try:
                _handle(m, led, book, repo, steps, entry, pr, now, out)
            except core.GitHubError as exc:
                out["errors"].append(f"{repo}#{pr['number']}: {exc}")
    m.set_meta(auto_error="; ".join(out["errors"])[:300])
    out["ok"] = not out["errors"]
    return out


def _open_prs(m: core.Mirror, owner: str, name: str) -> tuple:
    """Every open pull request of one repository, a page at a time. ``(nodes, complete)``: ``complete`` is False
    only when the page limit was reached with more still open, which the caller reports instead of skipping quietly."""
    nodes: list = []
    after = None
    for _ in range(core.AUTO_MAX_PAGES):
        data = m._graphql(core.AUTO_QUERY, {"o": owner, "n": name, "f": core.AUTO_PAGE, "after": after})
        conn = (data.get("repository") or {}).get("pullRequests") or {}
        nodes.extend(conn.get("nodes") or [])
        info = conn.get("pageInfo") or {}
        after = info.get("endCursor")
        if not info.get("hasNextPage") or not after:
            return nodes, True
    return nodes, False


def verify_plan(m: core.Mirror, led: Ledger, repo: str, number: int, head: str, key: str, now) -> bool:
    """Read the pull request from GitHub right now. ``True`` only when it is open and still at ``head``. A moved head
    or a closed pull request settles the claimed send as skipped; a read that fails puts it back in the queue, so
    nothing is sent for a head that was not confirmed current."""
    owner, name = repo.split("/", 1)
    try:
        data = m._graphql(core.AUTO_HEAD_QUERY, {"o": owner, "n": name, "p": int(number)})
    except core.GitHubError as exc:
        led.release(key, f"Could not confirm the head: {exc}", now)
        return False
    pr = (data.get("repository") or {}).get("pullRequest") or {}
    if pr.get("state") == "OPEN" and pr.get("headRefOid") == head:
        return True
    led.settle_claimed(key, "skipped", "The head changed or the pull request closed before this was sent.", now)
    return False


def verify_claimed(m: core.Mirror, key: str, led: Optional[Ledger] = None) -> bool:
    """The page asks just before it sends a claimed plan whether its head is still current."""
    led = led or Ledger()
    row = led.claimed(key)
    return bool(row) and verify_plan(m, led, row["repo"], row["number"], row["head"], key, m.clock())


def _unmet(gates: list) -> str:
    return "; ".join(f"{g['label']} ({g['detail']})" for g in gates if not g["ok"])[:300]


def _handle(m, led: Ledger, book: core.Origins, repo: str, steps: list, entry: dict, pr: dict, now, out: dict) -> None:
    from . import service
    n, head, author = pr["number"], pr["head"], pr["author"]
    if not core.HEAD_RE.match(head) or not n:
        return
    login = (m.meta("login") or "").lower()
    others = pr["reviews"]
    blocking = any(s == BLOCKING for s in others.values()) or pr["unresolved"] > 0
    mark = lambda step, state, why: led.settle(repo, n, head, step, state, why, now)

    if pr["draft"]:
        for step in steps:
            mark(step, "waiting", "Draft pull requests are left alone.")
        return

    if "review" in steps:
        if others:
            mark("review", "done", "Reviewed on this head by " + ", ".join(sorted(others)) + ".")
        else:
            mark("review", "waiting", "Waiting for the scheduled review that already covers this repository; "
                                      "this plugin starts none.")
    if "own-review" in steps:
        if others:
            mark("own-review", "done", "Reviewed on this head by " + ", ".join(sorted(others)) + ".")
        elif repo.lower() not in {r.lower() for r in core._tokens(m.conf.get("auto_review_released"))}:
            mark("own-review", "skipped", "The scheduled review still covers this repository. List it in "
                                          "auto_review_released once that is switched off, so only one runs.")
        elif pr["ci"] in ("", "PENDING", "EXPECTED"):
            mark("own-review", "waiting", "CI has not settled on this head.")
        else:
            chosen, note = service.choose_reviewer(service._accounts(m), author)
            if not chosen:
                mark("own-review", "skipped", note)
            else:
                prompt = service.REVIEW_PROMPT.format(
                    repo=repo, number=n, url=f"https://github.com/{repo}/pull/{n}", account=chosen["id"],
                    how=service.REVIEW_HOW[chosen["kind"]].format(account=chosen["id"]))
                plan = {"ok": True, "kind": "review", "prompt": prompt, "account": chosen["id"],
                        "target": {"type": "profile", "profile": core.profile_setting(m.conf, "review_profile")}}
                if led.queue(repo, n, head, "own-review", plan, f"Review as {chosen['id']} queued.", now):
                    out["queued"].append(key_of(repo, n, head, "own-review"))

    if "work" in steps:
        origin = book.lookup(repo, n)
        capped = led.rounds(repo, n) >= core.auto_work_rounds(m.conf)
        if not blocking:  # requested changes and unresolved threads are independent triggers; no review is needed
            mark("work", "waiting", "No requested changes or open threads on this head." if others
                 else "No review or open threads on this head yet.")
        elif not (author.lower() == login or origin):
            mark("work", "skipped", "You did not open this pull request, so no agent is sent to it.")
        elif capped:
            mark("work", "skipped", f"Stopped after {core.auto_work_rounds(m.conf)} rounds of work on this pull "
                                    "request; a person decides what happens next.")
        else:
            fallback = {"type": "profile", "profile": core.profile_setting(m.conf, "fallback_profile")}
            target = ({"type": "session", "session_id": origin["session_id"], "profile": origin["profile"]}
                      if origin else fallback)
            plan = {"ok": True, "kind": "agent", "route": "origin" if origin else "fallback", "target": target,
                    "fallback": fallback,
                    "prompt": service.AGENT_PROMPT.format(repo=repo, number=n, url=f"https://github.com/{repo}/pull/{n}")}
            if led.queue(repo, n, head, "work", plan, "Work on comments queued (" + plan["route"] + ").", now):
                out["queued"].append(key_of(repo, n, head, "work"))

    if "merge" in steps:
        _merge(m, led, repo, pr, now, out)


def _merge(m, led: Ledger, repo: str, pr: dict, now, out: dict) -> None:
    """Merge only when the live gate holds on this exact head. The cheap checks from the list come first so a
    waiting pull request costs no extra call; the gate is then read live, claimed, and read again right before the
    normal merge pinned to that head."""
    from . import service
    n, head = pr["number"], pr["head"]
    prior = led.get(repo, n, head, "merge")
    if prior and (prior["state"] in TERMINAL or (prior["state"] == "claimed" and now - prior["at"] < core.AUTO_STALE)
                  or (prior["state"] == "failed" and (prior["attempts"] >= core.AUTO_ATTEMPTS
                                                      or now - prior["at"] < core.AUTO_RETRY))):
        return  # already handled, in flight, or backing off: no further GitHub call for this head
    approved = any(s == "APPROVED" for s in pr["reviews"].values())
    if not approved:
        led.settle(repo, n, head, "merge", "waiting", "Waiting for a fresh approval on this head.", now)
        return
    if pr["ci"] != "SUCCESS" or pr["unresolved"] or not pr["threads_ok"]:
        why = (f"CI on {head[:8]} is {pr['ci'].lower() or 'not reported'}." if pr["ci"] != "SUCCESS"
               else f"{pr['unresolved']} unresolved thread(s).")
        led.settle(repo, n, head, "merge", "waiting", why, now)
        return
    gate = m.merge_gate(repo, n)
    if not gate["ok"] or gate["head"] != head:
        led.settle(repo, n, head, "merge", "waiting", "Not ready: " + (_unmet(gate["gates"]) or "the head moved."), now)
        return
    if not led.begin_merge(repo, n, head, now):
        return
    try:
        again = m.merge_gate(repo, n)  # the last look, immediately before the merge
        if not again["ok"] or again["head"] != head:
            led.settle(repo, n, head, "merge", "waiting", "Not merged: the pull request changed while checking. "
                                                          "The cycle starts again.", now)
            _release(led, repo, n, head, now)
            return
        done = m.merge(repo, n, head, service.merge_method(m.conf))
    except core.GitHubError as exc:
        led.finish_merge(repo, n, head, "failed", str(exc), now)
        raise
    if done.get("ok"):
        led.finish_merge(repo, n, head, "done", "Merged at " + head[:8] + ".", now)
        out["merged"].append(f"{repo}#{n}")
        service.broadcast()
    else:
        led.finish_merge(repo, n, head, "failed", done.get("message") or "GitHub did not merge it.", now)


def _release(led: Ledger, repo: str, n: int, head: str, now) -> None:
    """Put a claimed merge back to waiting without using an attempt."""
    led.finish_merge(repo, n, head, "waiting", "Not merged: the pull request changed while checking.", now)


# --------------------------------------------------------------------------- what the page and the hook call

def status(m: core.Mirror, ledger: Optional[Ledger] = None) -> dict:
    """What the page shows: per opted-in repository its steps, which are paused and who the runner is, and the
    recent ledger rows (what was done, what is waited on, why something was skipped), plus the last pass's error."""
    cfg = core.auto_config(m.conf)
    if not cfg:
        return {"enabled": False, "repos": [], "rows": [], "error": ""}
    released = {r.lower() for r in core._tokens(m.conf.get("auto_review_released"))}
    repos = []
    for key, e in cfg.items():
        runner = ("this plugin" if "own-review" in e["steps"] and key in released
                  else "scheduled review (existing)" if "review" in e["steps"] else "")
        repos.append({"repo": e["repo"], "steps": e["steps"], "paused": sorted(e["paused"]),
                      "active": core.auto_active(e), "review_runner": runner})
    return {"enabled": True, "repos": repos, "rows": (ledger or Ledger()).rows(set(cfg)),
            "error": m.meta("auto_error")}


def next_plans(m: core.Mirror, ledger: Optional[Ledger] = None, origins: Optional[core.Origins] = None) -> dict:
    """Run a pass if one is due, then hand the page the sends it should make. Each is claimed, so two windows never
    get the same one."""
    cfg = core.auto_config(m.conf)
    if not cfg:
        return {"ok": True, "plans": []}
    led = ledger or Ledger()
    try:
        run_pass(m, led, origins)
    except core.GitHubError:
        pass
    active = {k: set(core.auto_active(e)) for k, e in cfg.items() if core.auto_active(e)}
    now = m.clock()
    plans = [p for p in led.claim_queued(active, now)
             if verify_plan(m, led, p["repo"], p["number"], p["head"], p["key"], now)]
    return {"ok": True, "plans": plans}
