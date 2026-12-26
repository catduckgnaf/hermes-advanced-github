"""Background runs of Review and Work on comments: one record per action, pull request and head commit.

The Desktop page starts the work detached through the gateway's session API and reports how it is going; this keeps
the answer, so a reload or a restart picks the run up again instead of starting a second one. A record holds only
ids, a profile name, a state and a short reason: never a prompt, a command, an output or a credential. A damaged
or missing file means "no run known", never an exception to the caller that renders a page.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Optional

from . import core

ACTIONS = ("review", "work")
ACTIVE = ("queued", "running")
TERMINAL = ("completed", "failed", "cancelled")
STATES = ACTIVE + TERMINAL
UNSENT = 180             # a run the page never handed to the gateway (window closed mid-start) is closed after this
STALE = 6 * 3600          # an unfinished run nothing has reported on for this long is closed as failed
UNCONFIRMED = 600         # a run claimed for sending that the gateway never confirmed is closed (Retry keeps its ids)
KEEP = 7 * 86400          # finished runs are kept this long (the row shows the latest one)
KEEP_ROWS = 500
CHAT_KEEP = 90 * 86400    # a local review chat is remembered this long
ADMISSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,159}$")
# Anything that looks like a credential is removed from a reason before it is stored or shown.
SECRET_RE = re.compile(r"(?i)(gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,}|sk-[A-Za-z0-9_-]{8,}|"
                       r"authorization[=:\s]+(?:bearer\s+)?\S+|bearer\s+\S+|(?:token|password|secret)[=:\s]+\S+)")
COLUMNS = ("id", "key", "attempt", "action", "repo", "number", "head", "account", "state", "detail", "profile",
           "session_id", "admission_id", "request_id", "submission_id", "cancel_requested", "created_at",
           "updated_at")  # ``sending`` and ``settled_by`` stay in the file and out of the page's view


def runs_path() -> Path:
    """The active profile's ``runs.db`` beside ``origins.db``; shared only with ``shared_mirror: true``."""
    return core.origins_path().with_name("runs.db")


def key_of(action: str, repo: str, number: int, head: str) -> str:
    return f"{action}:{repo.lower()}#{int(number)}@{head}"


def clean_detail(text: Any) -> str:
    return SECRET_RE.sub("[removed]", str(text or "").replace("\n", " "))[:300]


def _hex(*parts: Any) -> str:
    return hashlib.sha256(":".join(str(p) for p in parts).encode()).hexdigest()


def public(row: Optional[dict]) -> Optional[dict]:
    if not row:
        return None
    out = {k: row[k] for k in COLUMNS if k in row}
    out["cancel_requested"] = bool(out.get("cancel_requested"))
    out["active"] = out["state"] in ACTIVE
    return out


class Runs:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else runs_path()

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE IF NOT EXISTS run(id TEXT PRIMARY KEY, key TEXT NOT NULL, attempt INTEGER NOT NULL, "
                   "action TEXT NOT NULL, repo TEXT NOT NULL, number INTEGER NOT NULL, head TEXT NOT NULL, "
                   "account TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', "
                   "profile TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '', "
                   "admission_id TEXT NOT NULL DEFAULT '', request_id TEXT NOT NULL, submission_id TEXT NOT NULL, "
                   "cancel_requested INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
        have = {r["name"] for r in db.execute("PRAGMA table_info(run)")}
        if "sending" not in have:
            db.execute("ALTER TABLE run ADD COLUMN sending INTEGER NOT NULL DEFAULT 0")
        if "settled_by" not in have:
            db.execute("ALTER TABLE run ADD COLUMN settled_by TEXT NOT NULL DEFAULT ''")
        db.execute("CREATE INDEX IF NOT EXISTS run_key ON run(key, attempt)")
        db.execute("CREATE TABLE IF NOT EXISTS chat(key TEXT PRIMARY KEY, profile TEXT NOT NULL, session_id TEXT NOT NULL, "
                   "sent INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL)")
        return db

    # ------------------------------------------------------------------ starting

    def start(self, action: str, repo: str, number: int, head: str, account: str = "", retry: bool = False,
              now: Optional[float] = None) -> tuple[str, Optional[dict]]:
        """Open a run for this action, pull request and head, unless one exists. Answers ``("started", run)`` for a
        new run, ``("active", run)`` while an earlier one is queued or running (a double click, a second window, a
        reload or a restart lands here), ``("done", run)`` when one already completed for this head, and
        ``("retry", run)`` when the last one failed or was cancelled and ``retry`` was not asked for. A new head
        is a new key, so a finished run for an older head is never reused. ``("error", None)`` when the file
        cannot be used: nothing is started without a record."""
        now = time.time() if now is None else now
        key = key_of(action, repo, number, head)
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    self._expire(db, now, key)
                    last = db.execute("SELECT * FROM run WHERE key=? ORDER BY attempt DESC LIMIT 1", (key,)).fetchone()
                    # COMMIT, not ROLLBACK: a close made just above (unsent or silent) must stick even when this
                    # call starts nothing.
                    if last and last["state"] in ACTIVE:
                        db.execute("COMMIT")
                        return "active", dict(last)
                    if last and last["state"] == "completed":
                        db.execute("COMMIT")
                        return "done", dict(last)
                    if last and not retry:
                        db.execute("COMMIT")
                        return "retry", dict(last)
                    attempt = (last["attempt"] if last else 0) + 1
                    rid = f"r{_hex(key)[:12]}-{attempt}"
                    # The one rule that keeps a retry from doing the work twice: the last attempt may be in the
                    # gateway (it was claimed for sending) and the gateway itself never said how it ended (any end
                    # the page or this file decided: a lost submit answer, a closed window, hours of silence). The
                    # retry then keeps that attempt's request and submission ids, so the gateway's durable admission
                    # answers it with the prompt it already holds, if it holds one, instead of admitting a second.
                    # Only an end the gateway's receipt reported, or one decided before anything was sent, gets
                    # fresh ids.
                    carry = bool(last and last["sending"] and last["settled_by"] != "gateway")
                    request_id = last["request_id"] if carry else _hex(rid, "request")[:32]
                    submission_id = last["submission_id"] if carry else _hex(rid, "submission")[:32]
                    db.execute("INSERT INTO run(id, key, attempt, action, repo, number, head, account, state, detail, "
                               "request_id, submission_id, created_at, updated_at) "
                               "VALUES(?,?,?,?,?,?,?,?,'queued','Queued.',?,?,?,?)",
                               (rid, key, attempt, action, repo, int(number), head, account or "",
                                request_id, submission_id, now, now))
                    cutoff = now - KEEP
                    db.execute("DELETE FROM run WHERE state IN ('completed','failed','cancelled') AND updated_at < ?", (cutoff,))
                    db.execute("DELETE FROM run WHERE id NOT IN (SELECT id FROM run ORDER BY updated_at DESC LIMIT ?)", (KEEP_ROWS,))
                    row = db.execute("SELECT * FROM run WHERE id=?", (rid,)).fetchone()
                    db.execute("COMMIT")
                    return "started", dict(row)
                except Exception:
                    db.execute("ROLLBACK")
                    raise
        except (sqlite3.Error, OSError):
            return "error", None

    # ------------------------------------------------------------------ reporting

    @classmethod
    def _expire(cls, db: sqlite3.Connection, now: float, key: Optional[str] = None) -> None:
        """Close the open runs nobody can still finish, so none blocks its key. Inside the caller's transaction.

        - Never handed to the gateway (no claim, no admission) for ``UNSENT``: the window closed mid-start.
        - Claimed for sending but never confirmed (no admission) for ``UNCONFIRMED``: the window closed between
          the claim and the gateway's answer. The gateway may hold it, and that is safe: the run is settled here,
          so its Retry keeps the same request and submission ids and durable admission answers with the prompt it
          already holds (the carry rule in ``start``).
        - Admitted but silent for ``STALE``."""
        sql = "SELECT id, admission_id, sending, updated_at FROM run WHERE state IN ('queued','running')"
        rows = db.execute(sql + (" AND key=?" if key else ""), ((key,) if key else ())).fetchall()
        for r in rows:
            # Dated when the rule closed it, not when it was noticed, so a run silent for days is not shown as new.
            age, at = now - r["updated_at"], r["updated_at"]
            if not r["admission_id"] and not r["sending"] and age >= UNSENT:
                cls._settle(db, r["id"], "failed", "It never reached the gateway.", at + UNSENT)
            elif not r["admission_id"] and r["sending"] and age >= UNCONFIRMED:
                cls._settle(db, r["id"], "failed", "The gateway never confirmed the request. Retry asks again under "
                            "the same request, so it is never sent twice.", at + UNCONFIRMED)
            elif age >= STALE:
                cls._settle(db, r["id"], "failed", "No answer from the run for hours; closed.", at + STALE)

    @staticmethod
    def _settle(db: sqlite3.Connection, rid: str, state: str, detail: str, now: float) -> None:
        db.execute("UPDATE run SET state=?, detail=?, settled_by='here', updated_at=? WHERE id=?",
                   (state, clean_detail(detail), now, rid))

    def get(self, rid: Any) -> Optional[dict]:
        try:
            with closing(self._open()) as db:
                row = db.execute("SELECT * FROM run WHERE id=?", (str(rid),)).fetchone()
            return dict(row) if row else None
        except (sqlite3.Error, OSError):
            return None

    def report(self, rid: Any, state: Any = None, detail: Any = None, profile: Any = None, session_id: Any = None,
               admission_id: Any = None, sending: bool = False, receipt: bool = False,
               now: Optional[float] = None) -> Optional[dict]:
        """Record how a run is going and answer the record as it now stands (``None`` for an unknown run or a file
        that cannot be used). A finished run never changes again, so two windows reporting the same run cannot
        disagree: the first terminal answer wins. ``queued`` never follows ``running``. Ids are checked; a reason
        is stripped of anything that looks like a credential. ``sending`` is the page claiming the run right before
        it submits the prompt: from then on a cancel only asks (``cancel_requested``) and the run stays open until
        the gateway's receipt says how it ended; a run already cancelled answers as cancelled and is not claimed.

        Who may end a run: once the gateway has admitted it, only Hermes' own record of the admission can
        (``receipt``, set by ``service.run_report`` after ``ledger.verified_end`` read it, never taken from a request), so a
        lost connection, an unrecognized answer or a refused cancel can never show a run as over while it may still
        be working; such a report keeps its reason and the run stays open. Before admission the page may end it
        (nothing was sent, or the send went unconfirmed, which ``start`` then retries under the same ids)."""
        now = time.time() if now is None else now
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    row = db.execute("SELECT * FROM run WHERE id=?", (str(rid),)).fetchone()
                    if not row:
                        db.execute("ROLLBACK")
                        return None
                    if row["state"] in TERMINAL:
                        db.execute("ROLLBACK")
                        return dict(row)
                    sets, args = [], []
                    if sending is True:
                        sets.append("sending=1")
                    admitted = bool(row["admission_id"]) or (isinstance(admission_id, str) and ADMISSION_RE.match(admission_id))
                    ending = state in TERMINAL
                    if ending and admitted and receipt is not True:
                        state = None                       # not the gateway's word: the run stays open
                    if state in STATES and not (state == "queued" and row["state"] == "running"):
                        sets.append("state=?")
                        args.append(state)
                        if state in TERMINAL:
                            sets.append("settled_by=?")
                            args.append("gateway" if receipt is True and admitted else "page")
                    if detail is not None:
                        sets.append("detail=?")
                        args.append(clean_detail(detail))
                    if isinstance(profile, str) and core.PROFILE_RE.match(profile):
                        sets.append("profile=?")
                        args.append(profile)
                    if isinstance(session_id, str) and core.SESSION_RE.match(session_id):
                        sets.append("session_id=?")
                        args.append(session_id)
                    if isinstance(admission_id, str) and ADMISSION_RE.match(admission_id):
                        sets.append("admission_id=?")
                        args.append(admission_id)
                    if sets:
                        db.execute(f"UPDATE run SET {', '.join(sets)}, updated_at=? WHERE id=?", (*args, now, row["id"]))
                    row = db.execute("SELECT * FROM run WHERE id=?", (row["id"],)).fetchone()
                    db.execute("COMMIT")
                    return dict(row)
                except Exception:
                    db.execute("ROLLBACK")
                    raise
        except (sqlite3.Error, OSError):
            return None

    def cancel(self, rid: Any, now: Optional[float] = None) -> Optional[dict]:
        """The user asked to cancel. A run the page has not started sending (no claim, no admission) is cancelled here
        and the page stops before sending; one it is sending or has sent is marked ``cancel_requested`` and stays as
        it is until the gateway says it ended, so the row never claims a cancellation that did not happen. The read,
        the decision and the write are one transaction, the same lock the page's claim for sending takes, so a claim
        and a cancel are ordered: whichever lands second sees the other."""
        now = time.time() if now is None else now
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    row = db.execute("SELECT * FROM run WHERE id=?", (str(rid),)).fetchone()
                    if not row or row["state"] in TERMINAL:
                        db.execute("ROLLBACK")
                        return dict(row) if row else None
                    if not row["admission_id"] and not row["sending"]:
                        self._settle(db, row["id"], "cancelled", "Cancelled before it was sent.", now)
                    else:
                        db.execute("UPDATE run SET cancel_requested=1, updated_at=? WHERE id=?", (now, row["id"]))
                    row = db.execute("SELECT * FROM run WHERE id=?", (row["id"],)).fetchone()
                    db.execute("COMMIT")
                    return dict(row)
                except Exception:
                    db.execute("ROLLBACK")
                    raise
        except (sqlite3.Error, OSError):
            return None

    # ------------------------------------------------------------------ local review chats

    def chat(self, key: str) -> Optional[dict]:
        """The visible chat opened for this pull request and head, or ``None``."""
        try:
            with closing(self._open()) as db:
                row = db.execute("SELECT profile, session_id, sent FROM chat WHERE key=?", (key,)).fetchone()
        except (sqlite3.Error, OSError):
            return None
        if not row or not core.PROFILE_RE.match(row["profile"]) or not core.SESSION_RE.match(row["session_id"]):
            return None
        return {"profile": row["profile"], "session_id": row["session_id"], "sent": bool(row["sent"])}

    def chat_save(self, key: str, profile: str, session_id: str, sent: Optional[bool] = None,
                  now: Optional[float] = None) -> bool:
        """Remember the chat. ``sent`` ``True`` claims the one send of the prompt, ``False`` gives the claim back and
        ``None`` leaves it as it is. ``False`` is answered, and nothing changes, when another chat is already
        remembered for this key, the send is already claimed or the file cannot be written."""
        now = time.time() if now is None else now
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")   # an error leaves the transaction to be rolled back on close
                db.execute("DELETE FROM chat WHERE updated_at < ?", (now - CHAT_KEEP,))
                row = db.execute("SELECT session_id, sent FROM chat WHERE key=?", (key,)).fetchone()
                if row and (row["session_id"] != session_id or (sent is True and row["sent"])):
                    db.execute("ROLLBACK")
                    return False
                value = int(sent) if sent is not None else (row["sent"] if row else 0)
                db.execute("INSERT OR REPLACE INTO chat VALUES(?, ?, ?, ?, ?)", (key, profile, session_id, value, now))
                db.execute("DELETE FROM chat WHERE key NOT IN (SELECT key FROM chat ORDER BY updated_at DESC LIMIT ?)",
                           (KEEP_ROWS,))
                db.execute("COMMIT")
            return True
        except (sqlite3.Error, OSError):
            return False

    def chat_forget(self, key: str, session_id: str) -> bool:
        """Drop the record of a chat that no longer exists (only while it still names that chat)."""
        try:
            with closing(self._open()) as db:
                db.execute("DELETE FROM chat WHERE key=? AND session_id=?", (key, session_id))
            return True
        except (sqlite3.Error, OSError):
            return False

    # ------------------------------------------------------------------ reading

    def _expired(self, db: sqlite3.Connection, now: float) -> None:
        """Apply ``_expire`` before a read, so the page sees a closed run (with Retry) without having to start one."""
        db.execute("BEGIN IMMEDIATE")
        try:
            self._expire(db, now)
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise

    def active(self, now: Optional[float] = None) -> list[dict]:
        now = time.time() if now is None else now
        try:
            with closing(self._open()) as db:
                self._expired(db, now)
                return [dict(r) for r in db.execute("SELECT * FROM run WHERE state IN ('queued','running') ORDER BY created_at")]
        except (sqlite3.Error, OSError):
            return []

    def latest(self, now: Optional[float] = None) -> dict:
        """The newest run per action and pull request, as ``{"owner/repo#n": {"review": run, "work": run}}``."""
        now = time.time() if now is None else now
        out: dict[str, dict] = {}
        try:
            with closing(self._open()) as db:
                self._expired(db, now)
                rows = db.execute("SELECT * FROM run WHERE updated_at >= ? ORDER BY created_at, attempt", (now - KEEP,)).fetchall()
        except (sqlite3.Error, OSError):
            return {}
        for r in rows:
            out.setdefault(f"{r['repo']}#{r['number']}", {})[r["action"]] = public(dict(r))
        return out
