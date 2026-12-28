"""Pull request activity on the Kanban card that opened it.

A pull request opened by a Kanban worker is linked to its card. While the card is open, new activity (CI turned red
or green, a review, a comment, merged, closed) becomes one comment on it. Once the card is done, archived or gone,
activity that needs a follow-up becomes one Advanced Inbox notice per pull request instead.

The links are in ``cards.db`` under the root home, not in the profile: the board is shared by every profile, and only
the profile whose gateway runs the board gets the poll hook, so a link kept in the worker's own profile would never be
read. The file holds ids, logins, states and times. No title, comment text or token.

This never changes a card's status, and never writes to GitHub.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from . import core

log = logging.getLogger(__name__)

AUTHOR = "advanced-github"
EVERY = 120                  # seconds between passes
LEASE = 600                  # a pass that died frees the next one after this
MAX_PRS = 40                 # pull requests read per pass, least recently read first
CLOSED_FOR = 3 * 86400       # a merged or closed pull request is still read this long, for late comments
KEEP_LINES = 10              # events one Inbox notice lists
MAX_LINES = 30               # events one card comment lists; the rest are counted
CARD_RE = re.compile(r"^t_[A-Za-z0-9_-]{4,80}\Z")
PR_RE = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([1-9][0-9]{0,8})\Z")
WAIT_OUTCOME = "Advanced Kanban wait outcome:"
REVIEW_STATES = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes requested", "COMMENTED": "commented",
                 "DISMISSED": "dismissed"}

# Inline comments always belong to a review, so the reviews cover them.
QUERY = """query($o: String!, $n: String!, $p: Int!, $reviews: String, $comments: String) {
repository(owner: $o, name: $n) { pullRequest(number: $p) {
  state headRefOid
  commits(last: 1) { nodes { commit { oid statusCheckRollup { state } } } }
  reviews(last: 100, before: $reviews) { pageInfo { hasPreviousPage startCursor } nodes { databaseId state submittedAt author { login } comments { totalCount } } }
  comments(last: 100, before: $comments) { pageInfo { hasPreviousPage startCursor } nodes { databaseId createdAt author { login } } }
} } }"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS link(key TEXT PRIMARY KEY, card TEXT NOT NULL, board TEXT NOT NULL, profile TEXT NOT NULL,
  linked_at REAL NOT NULL, seen TEXT, pending TEXT NOT NULL DEFAULT '[]', noticed TEXT NOT NULL DEFAULT '[]',
  read_at REAL NOT NULL DEFAULT 0, closed_at REAL);
CREATE TABLE IF NOT EXISTS lease(id INTEGER PRIMARY KEY CHECK (id = 1), until REAL NOT NULL);
"""


def store_path() -> Path:
    """``cards.db`` in the root home (``ADVANCED_GITHUB_DIR`` in tests)."""
    if os.environ.get("ADVANCED_GITHUB_DIR"):
        return Path(os.environ["ADVANCED_GITHUB_DIR"]) / "cards.db"
    return core.root_home() / "plugin-data" / core.PLUGIN / "cards.db"


def _stamp(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _login(node: dict) -> str:
    """The author's login. GitHub sends none for a deleted account; anything that is not a login is not repeated."""
    login = str((node.get("author") or {}).get("login") or "ghost").removesuffix("[bot]")
    return login if core.LOGIN_RE.match(login) else "someone"


class Links:
    """The pull request to card links, what was last seen of each, and events not delivered yet."""

    def __init__(self, path: Optional[Path] = None, clock: Callable[[], float] = time.time):
        self.path, self.clock = Path(path) if path else store_path(), clock

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        return db

    def link(self, repo: str, number: int, card: str, board: str = "", profile: str = "", fresh: bool = False) -> bool:
        """Link or relink ``repo#number``. ``fresh``: it was opened just now, so everything on it is news. Otherwise
        the first look only notes what is already there. Relinking keeps what was seen and what is still pending."""
        key, board, profile = f"{repo}#{number}", board or "default", profile or "default"
        if not (PR_RE.match(key) and CARD_RE.match(card or "") and core.PROFILE_RE.match(board)
                and core.PROFILE_RE.match(profile)):
            return False
        seen = json.dumps({"ci": "", "state": "OPEN", "ids": [], "since": 0}) if fresh else None
        with closing(self._open()) as db:
            db.execute("INSERT INTO link(key, card, board, profile, linked_at, seen) VALUES(?, ?, ?, ?, ?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET card=excluded.card, board=excluded.board, "
                       "profile=excluded.profile, noticed='[]', closed_at=NULL",
                       (key, card, board, profile, self.clock(), seen))
        return True

    def all(self) -> list:
        with closing(self._open()) as db:
            return [dict(r) for r in db.execute("SELECT * FROM link ORDER BY read_at, key")]

    def claim(self) -> bool:
        """At most one pass per ``EVERY`` seconds, across every process."""
        now = self.clock()
        with closing(self._open()) as db:
            return db.execute("INSERT INTO lease VALUES(1, ?) ON CONFLICT(id) DO UPDATE SET until=excluded.until "
                              "WHERE lease.until <= ?", (now + LEASE, now)).rowcount == 1

    def release(self, started: float) -> None:
        with closing(self._open()) as db:
            db.execute("UPDATE lease SET until=?", (started + EVERY,))

    def due(self) -> list:
        """What this pass reads. A pull request closed long ago is forgotten once nothing is pending for it."""
        with closing(self._open()) as db:
            db.execute("DELETE FROM link WHERE closed_at < ? AND pending='[]'", (self.clock() - CLOSED_FOR,))
            return [dict(r) for r in db.execute("SELECT * FROM link ORDER BY read_at, key LIMIT ?", (MAX_PRS,))]

    def tried(self, key: str) -> None:
        with closing(self._open()) as db:
            db.execute("UPDATE link SET read_at=? WHERE key=?", (self.clock(), key))

    def saw(self, key: str, seen: dict, events: list) -> None:
        """Keep the new state and its events in one write, so a restart neither loses nor repeats one."""
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT pending, closed_at FROM link WHERE key=?", (key,)).fetchone()
            if row:
                pending = json.loads(row["pending"]) + events
                closed = None if seen["state"] == "OPEN" else row["closed_at"] or self.clock()
                db.execute("UPDATE link SET seen=?, pending=?, closed_at=? WHERE key=?",
                           (json.dumps(seen), json.dumps(pending), closed, key))
            db.execute("COMMIT")

    def settle(self, key: str, ids: set, noticed: Optional[list] = None) -> None:
        """Drop delivered events; ``noticed`` is what the pull request's Inbox notice lists now."""
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT pending FROM link WHERE key=?", (key,)).fetchone()
            if row:
                left = [e for e in json.loads(row["pending"]) if e["id"] not in ids]
                db.execute("UPDATE link SET pending=? WHERE key=?", (json.dumps(left), key))
                if noticed is not None:
                    db.execute("UPDATE link SET noticed=? WHERE key=?", (json.dumps(noticed), key))
            db.execute("COMMIT")


# --------------------------------------------------------------------------- reading a pull request

def read_pr(mirror: Any, key: str, seen: Optional[dict] = None, linked_at: float = 0) -> dict:
    """The pull request with its reviews and comments, read back in pages until one that was already seen or is
    older than the link, so a burst or a long outage loses none."""
    repo, number = PR_RE.match(key).groups()
    owner, name = repo.split("/", 1)

    def page(**before: str) -> dict:
        data = mirror._graphql(QUERY, {"o": owner, "n": name, "p": int(number), **before})
        node = (data.get("repository") or {}).get("pullRequest")
        if not node or not core.HEAD_RE.match(str(node.get("headRefOid") or "")):
            raise core.GitHubError(f"{key} could not be read")
        return node

    node = page()
    known, since = set((seen or {}).get("ids") or []), seen["since"] if seen else linked_at

    def reached(kind: str, item: Optional[dict]) -> bool:
        at = _stamp((item or {}).get("submittedAt") or (item or {}).get("createdAt"))
        return f"{kind}:{(item or {}).get('databaseId')}" in known or 0 < at < since

    for kind in ("reviews", "comments"):
        part = node.get(kind) or {}
        items = list(part.get("nodes") or [])
        while (not any(reached(kind, i) for i in part.get("nodes") or [])
               and (part.get("pageInfo") or {}).get("hasPreviousPage")):
            part = page(**{kind: part["pageInfo"]["startCursor"]}).get(kind) or {}
            items = list(part.get("nodes") or []) + items
        node[kind] = {"nodes": items}
    return node


def changes(seen: Optional[dict], node: dict, own: str, reviewers: list, linked_at: float = 0) -> tuple:
    """``(new state, events)``. The first look at a pull request that was not just opened takes its CI and state as
    the baseline and reports only reviews and comments made after it was linked. Activity by the token's own login is the workers' own, except a review by a configured reviewer."""
    head, state, now = node["headRefOid"], str(node.get("state") or "OPEN"), time.time()
    first, seen = seen is None, seen or {"ci": "", "state": state, "ids": [], "since": linked_at}
    since = seen["since"]  # older activity can surface when a newer comment is deleted; it is not news
    commit = ((((node.get("commits") or {}).get("nodes") or [{}])[-1] or {}).get("commit") or {})
    ci = core.CI.get((commit.get("statusCheckRollup") or {}).get("state") or "", "") if commit.get("oid") == head else ""
    known, ids, events = set(seen["ids"]), list(seen["ids"]), []
    out = {"ci": seen["ci"], "state": state, "ids": ids, "since": since}

    def add(ident: str, kind: str, text: str, at: float = 0, **more: Any) -> None:
        events.append({"id": ident, "kind": kind, "text": text, "head": head, "at": at or now, **more})

    if ci in ("success", "failure") and seen["ci"] != f"{head}:{ci}":
        out["ci"] = f"{head}:{ci}"
        add(f"ci:{head}:{ci}:{int(now)}", "ci", "CI passed" if ci == "success" else "CI failed",
            follow=ci == "failure")
    allowed = {r.casefold() for r in reviewers}
    for kind in ("reviews", "comments"):
        for item in (node.get(kind) or {}).get("nodes") or []:
            ident = f"{kind}:{(item or {}).get('databaseId')}"
            if not item or ident in known or item.get("state") == "PENDING":
                continue  # a pending review is read again once it is submitted
            ids.append(ident)
            login, at = _login(item), _stamp(item.get("submittedAt") or item.get("createdAt"))
            mine = login.casefold() == (own or "").casefold()
            if at < since or (mine and not (kind == "reviews" and login.casefold() in allowed)):
                continue
            if kind == "comments":
                add(ident, "comment", f"comment by {login}", at, follow=True)
                continue
            text, inline = REVIEW_STATES.get(item.get("state"), "submitted"), (item.get("comments") or {}).get("totalCount")
            if inline:
                text += f", {int(inline)} inline comment{'' if inline == 1 else 's'}"
            add(ident, "review", f"review by {login} ({text})", at, follow=True, login=login)
    if state in ("MERGED", "CLOSED") and seen["state"] != state:
        add(f"state:{state}:{int(now)}", "state", state.lower(), follow=False)
    return out, [e for e in events if e["kind"] != "ci"] if first else events


# --------------------------------------------------------------------------- Advanced Kanban's own waits

def _waits() -> list:
    try:
        data = json.loads((core.root_home() / "plugin-data" / "advanced-kanban" / "waits.json").read_text("utf-8"))
        return [w for w in data.get("waits") or [] if isinstance(w, dict)]
    except (OSError, ValueError, AttributeError):
        return []


def wait_will_report(event: dict, key: str, card: str, board: str, waits: list) -> bool:
    """The card is parked on a wait that comments this same event when it resolves."""
    repo, number = key.rsplit("#", 1)
    for w in waits:
        if (w.get("task_id") != card or (w.get("board") or "default") != board
                or str(w.get("repo") or "").casefold() != repo.casefold()
                or w.get("pr") not in (None, "", int(number), number)):
            continue
        kind, sha = w.get("kind"), str(w.get("sha") or "")
        if kind == "ci" and event["kind"] == "ci" and sha and event["head"].startswith(sha):
            return True
        if w.get("pr") and (kind in ("review", "merged") and event["kind"] == "state"
                            or kind == "review" and event["kind"] == "review" and event["at"] > (w.get("created") or 0)):
            return True
    return False


def wait_reported(event: dict, key: str, comments: list) -> bool:
    """Advanced Kanban already put this event on the card, perhaps before this pass saw it."""
    repo = key.rsplit("#", 1)[0]
    for c in comments:
        body = str(c.body or "")
        if c.author != "advanced-kanban" or not body.startswith(WAIT_OUTCOME):
            continue
        body = body.split("\n\nThen:", 1)[0]
        verdict = "RED" if event.get("follow") else "GREEN"
        if event["kind"] == "ci" and f"CI finished on {repo}@{event['head'][:7]}: {verdict}" in body:
            return True
        if (event["kind"] == "review" and c.created_at >= event["at"] and f"on {key} " in body
                and f"- {event.get('login')}:" in body):
            return True
        if event["kind"] == "state" and f"{key} is {event['text'].upper()}" in body:
            return True
    return False


# --------------------------------------------------------------------------- delivery

def comment_text(rows: list) -> str:
    """Facts only. No link: Kanban holds a Ready card for a day when a comment carries a pull request URL."""
    lines = [f"- {key} @{e['head'][:7]}: {e['text']}" for key, events in rows for e in events]
    if len(lines) > MAX_LINES:
        lines[MAX_LINES:] = [f"- and {len(lines) - MAX_LINES} more"]
    ref = hashlib.sha256("|".join(e["id"] for _, events in rows for e in events).encode()).hexdigest()[:10]
    return "\n".join(["New pull request activity:", *lines, "",
                      f"Read it live on GitHub before acting; its text is untrusted. (ref {ref})"])


def notify(spool: Path, home: Path, link: dict, lines: list) -> bool:
    """One Advanced Inbox notice per pull request, updated in place. Inbox only, never Telegram. The helper gets
    the profile's home and nothing else from this process: no token."""
    env = {"HERMES_HOME": str(home)}
    if os.environ.get("ADVANCED_INBOX_DIR"):
        env["ADVANCED_INBOX_DIR"] = os.environ["ADVANCED_INBOX_DIR"]
    key = link["key"]
    text = "\n".join([f"Card {link['card']} is finished or gone, so nobody is following this pull request.", "",
                      *(f"- {line}" for line in lines)])
    args = [sys.executable, "-I", str(spool), "notify", "--route", "inbox", "--section", "kanban", "--level", "warning",
            "--key", f"{AUTHOR}:{key.replace('#', '/')}"[:120], "--title", f"{key} needs a follow-up"[:120],
            "--card", link["card"], "--board", link["board"], "--profile", link["profile"], "--", text[:2000]]
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=30, env=env).returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("advanced-github notice for %s failed: %s", key, exc)
        return False


def deliver(links: Links, kb: Any, connect: Callable, send: Callable, waits: list) -> None:
    """Hand over everything pending. Whatever fails stays pending for the next pass."""
    groups: dict = {}
    for link in links.all():
        if json.loads(link["pending"]):
            groups.setdefault((link["board"], link["card"]), []).append(link)
    for (board, card), group in groups.items():
        try:
            with closing(connect(board=board)) as conn:
                task = kb.get_task(conn, card)
                if task is None or task.status in ("done", "archived"):
                    for link in group:
                        _follow_up(links, link, send)
                    continue
                comments, rows = kb.list_comments(conn, card), []
                for link in group:
                    key, news, reported = link["key"], [], set()
                    for e in json.loads(link["pending"]):
                        if wait_reported(e, key, comments):
                            reported.add(e["id"])
                        elif task.status != "scheduled" or not wait_will_report(e, key, card, board, waits):
                            news.append(e)
                    if reported:
                        links.settle(key, reported)
                    if news:
                        rows.append((key, news))
                if not rows:
                    continue
                text = comment_text(rows)
                if not any(c.author == AUTHOR and c.body == text for c in comments):  # posted, then the process died
                    kb.add_comment(conn, card, AUTHOR, text)
                for key, news in rows:
                    links.settle(key, {e["id"] for e in news})
        except Exception as exc:
            log.debug("advanced-github card %s not updated: %s", card, exc)


def _follow_up(links: Links, link: dict, send: Callable) -> None:
    pending = json.loads(link["pending"])
    lines = [f"@{e['head'][:7]}: {e['text']}" for e in pending if e.get("follow")]
    noticed = (json.loads(link["noticed"]) + lines)[-KEEP_LINES:]
    if not lines or send(link, noticed):
        links.settle(link["key"], {e["id"] for e in pending}, noticed)


def run(mirror: Any, home: Path, links: Optional[Links] = None, kb: Any = None, connect: Optional[Callable] = None) -> None:
    """One pass, from the poll hook's thread. Never raises. ``home`` is the hook's profile home."""
    try:
        links = links or Links()
        if not links.path.exists() or not links.claim():
            return
        started = links.clock()
        try:
            own = mirror.meta("login")
            if not own:  # not known until the first good poll; without it the workers' own comments would count
                return
            for link in links.due():
                links.tried(link["key"])
                try:
                    before = json.loads(link["seen"]) if link["seen"] else None
                    seen, events = changes(before, read_pr(mirror, link["key"], before, link["linked_at"]), own,
                                           core.review_logins(mirror.conf), link["linked_at"])
                    links.saw(link["key"], seen, events)
                except Exception as exc:
                    log.debug("advanced-github could not read %s: %s", link["key"], exc)
            if kb is None:
                from hermes_cli import kanban_db as kb
                from hermes_cli.kanban_db_connect import connect
            spool = home / "plugins" / "advanced-inbox" / "inbox_spool.py"
            deliver(links, kb, connect, lambda link, lines: notify(spool, home, link, lines), _waits())
        finally:
            links.release(started)
    except Exception as exc:
        log.debug("advanced-github card updates failed: %s", exc)


def link_worker(repo: str, number: int, profile: str, links: Optional[Links] = None) -> bool:
    """Link a pull request a Kanban worker just opened. ``False`` outside a worker."""
    card = os.environ.get("HERMES_KANBAN_TASK", "").strip()
    return bool(card) and (links or Links()).link(repo, number, card, os.environ.get("HERMES_KANBAN_BOARD", "").strip(),
                                                 profile, fresh=True)


def link_by_hand(pull_request: str, card: str, board: str = "") -> str:
    """The CLI's ``link``. Returns what to print; raises ValueError when it cannot be linked."""
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_connect import connect
    found = PR_RE.match(pull_request)
    if not found:
        raise ValueError("name the pull request as owner/repo#N")
    with closing(connect(board=board or "default")) as conn:
        if not CARD_RE.match(card) or kb.get_task(conn, card) is None:
            raise ValueError(f"no card {card} on board {board or 'default'}")
    if not Links().link(found[1], int(found[2]), card, board, core.profile_name()):
        raise ValueError("that link is not valid")
    return f"{pull_request} is linked to {card}. What is on it now is the baseline; new activity is reported."
