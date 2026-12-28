"""advanced-github core: a local mirror of the owner's GitHub notification inbox and open pull requests.

GitHub has no webhook for notifications, so this polls the Notifications API the way GitHub asks clients to:
conditional requests (``If-Modified-Since``; a 304 costs no rate limit) no more often than ``X-Poll-Interval``.
A full answer replaces the mirror, so it shows what GitHub's inbox shows (Done threads drop out).

Pull requests (the ones in the inbox, the owner's own open ones and those waiting on the owner's review) get
their state, CI rollup and review decision from one batched GraphQL query every ``PR_EVERY`` seconds.

One mirror per profile, under that profile's home (``plugin-data/advanced-github``); ``shared_mirror: true``
opts a profile into one mirror under the root home instead. Stdlib only; the token is the profile's
``GITHUB_TOKEN`` through Hermes' scoped secret lookup, and is never written anywhere.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import closing
from email.utils import formatdate
from pathlib import Path
from typing import Any, Callable, Optional

from . import gitea

PLUGIN = "advanced-github"
API = "https://api.github.com"
MIN_POLL = 60          # GitHub's usual X-Poll-Interval; never poll faster
FULL_EVERY = 600       # an unconditional refresh this often catches reads and Dones made elsewhere
PR_EVERY = 120         # pull request state and CI refresh
PAGE = 50
PR_BATCH = 40          # pull requests per GraphQL query
SEARCH_LIMIT = 50      # pull requests read per search (yours, review requested, your repositories)
PR_PAGE = 25           # pull requests asked for at a time, per search and by number
MIN_PAGE = 5           # the smallest page asked for when GitHub cannot answer a larger one
UNSEEN_ERRORS = ("NOT_FOUND", "FORBIDDEN", "INSUFFICIENT_SCOPES")  # GraphQL errors about one unreadable thing
LIMIT_ERRORS = ("RESOURCE_LIMITS_EXCEEDED", "MAX_NODE_LIMIT_EXCEEDED")
GITEA_HIDDEN_PER_POLL = 10  # hidden Gitea pull requests checked per poll; the rest take their turn
PREVIEW_REVIEW_LIMIT = 10  # review summaries inspected for a non-empty latest preview
PREVIEW_THREAD_LIMIT = 10  # review threads in the shared batched PR query
PREVIEW_BODY_CHARS = 400  # stored per preview; the page shows 280 and needs to know when it cut
DETAIL_COMMENT_LIMIT = 5  # comments returned for one expanded row
SCHEMA_VERSION = "6"
THREAD_RE = re.compile(r"^\d{1,20}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PR_API_RE = re.compile(r"^https://api\.github\.com/repos/([^/]+)/([^/]+)/pulls/(\d+)$")
ISSUE_API_RE = re.compile(r"^https://api\.github\.com/repos/([^/]+)/([^/]+)/issues/(\d+)$")
GITEA_PR_RE = re.compile(r"/repos/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(?:pulls|issues)/(\d{1,9})$")
DEFAULTS = {"poll_seconds": 60, "max_threads": 100, "shared_mirror": False, "ignored_repositories": "",
            # Automatic local cleanup for already-read inbox threads (0 disables each limit; local mirror only).
            "read_cleanup_max_age_days": 0, "read_cleanup_max_items": 0,
            # Who the page hands agent work to: a profile for pull requests Hermes did not open, the profile that
            # runs reviews, and the GitHub logins a review can be made as. ``review_account`` is the default and
            # ``review_accounts`` more choices (logins only, never credentials); the token's own login is always
            # offered too. Empty means "none configured": the token's own login is then the only choice.
            "fallback_profile": "coding", "review_profile": "coding", "review_account": "", "review_accounts": "",
            "merge_method": "squash", "card_updates": "auto",
            # Which review buttons a pull request row has, for your own repositories and for everyone else's:
            # ``post`` (a background review that posts), ``local`` (a review in a chat) or ``both``.
            "own_repo_review": "post", "outside_repo_review": "post",
            # Optional per repository automation, all off until a repository is listed (see ``auto_config``).
            "auto_repos": "", "auto_paused": "", "auto_work_rounds": 3, "auto_review_released": "",
            # Optional external source; disabled unless both URLs are configured and this profile has GITEA_TOKEN.
            "gitea_api_url": "", "gitea_web_url": ""}
REVIEW_MODES = ("post", "local", "both")
AUTO_STEPS = ("review", "own-review", "work", "merge")
AUTO_STALE = 600       # seconds before an interrupted claim may be taken again (nothing is sent before a claim settles)
AUTO_RETRY = 300       # seconds before a failed action is tried again
AUTO_ATTEMPTS = 3      # tries per repository, pull request, head and step
AUTO_EVERY = 60        # seconds between automation passes
AUTO_PAGE = 50         # open pull requests read per GraphQL page
AUTO_MAX_PAGES = 20    # pages per repository per pass (1000 pull requests); more is reported, never skipped quietly
AUTO_KEEP = 30 * 86400
PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,159}$")
PR_URL_RE = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)")
# Every repeat that can run past a separator is bounded: a newline is both a separator and whitespace, so an open
# ``\s*`` made a command with thousands of blank lines take quadratic time.
GH_PR_CREATE_RE = re.compile(r"(?:^|[;&|(\n])[ \t]*(?:[A-Za-z_][A-Za-z0-9_]*=\S{0,1000}\s{1,100}){0,20}gh\s{1,100}"
                             r"(?:-{1,2}\w[\w-]*(?:=\S+)?\s{1,100}(?:[^-\s]\S*\s{1,100})?){0,40}pr\s{1,100}create\b")
ORIGIN_KEEP = 2000     # pull request origins kept; the oldest go first
DISPATCH_WINDOW = 30   # seconds during which the same review or agent request is refused as a double click
# The page's categories, in order. A thread can be in several; "all" is everything. "waiting" lists open
# pull requests rather than notifications: yours waiting on a maintainer's review, and others' in your repos.
CATEGORIES = {"all": "All", "comments": "Comments", "issues": "Issues", "red": "PRs CI failing",
              "green": "PRs CI green", "waiting": "PRs waiting"}
SETTLED = ("approved", "changes_requested")  # a review decision that means nobody is waiting on a maintainer
CI = {"SUCCESS": "success", "FAILURE": "failure", "ERROR": "failure", "PENDING": "pending", "EXPECTED": "pending"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS thread(
  id TEXT PRIMARY KEY, repo TEXT NOT NULL, type TEXT, title TEXT, reason TEXT, unread INTEGER NOT NULL,
  updated_at REAL, last_read_at REAL, url TEXT, api_url TEXT, comment_url TEXT, comment_preview TEXT NOT NULL DEFAULT '',
  comment_preview_updated_at REAL, private INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'GitHub');
CREATE TABLE IF NOT EXISTS pr(
  key TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, title TEXT, url TEXT, author TEXT,
  state TEXT, draft INTEGER NOT NULL DEFAULT 0, ci TEXT, review TEXT, updated_at REAL,
  mine INTEGER NOT NULL DEFAULT 0, review_requested INTEGER NOT NULL DEFAULT 0, in_inbox INTEGER NOT NULL DEFAULT 0,
  in_my_repos INTEGER NOT NULL DEFAULT 0, comments TEXT NOT NULL DEFAULT '[]', comments_updated_at REAL NOT NULL DEFAULT 0,
  unhide_snapshot TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS pr_visibility(key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS dismissed(id TEXT PRIMARY KEY, updated_at REAL);
"""

# Columns added since the first release (schema 2). A mirror from any older version gets the ones it lacks.
ADDED_COLUMNS = {
    "thread": {"source": "TEXT NOT NULL DEFAULT 'GitHub'", "comment_preview": "TEXT NOT NULL DEFAULT ''",
               "comment_preview_updated_at": "REAL"},
    "pr": {"in_my_repos": "INTEGER NOT NULL DEFAULT 0", "comments": "TEXT NOT NULL DEFAULT '[]'",
           "comments_updated_at": "REAL NOT NULL DEFAULT 0", "unhide_snapshot": "TEXT NOT NULL DEFAULT '{}'"},
    "pr_visibility": {"snapshot": "TEXT NOT NULL DEFAULT '{}'", "after_poll": "INTEGER NOT NULL DEFAULT 0",
                      "checked": "INTEGER NOT NULL DEFAULT 0"},
}

# Hiding does not rely on the capped thread previews to notice a reply: GitHub submits every thread comment
# inside a review, so activityReviews carries its author and time however many comments follow it on the thread.
PR_FIELDS = f"""fragment P on PullRequest {{ number title url state isDraft reviewDecision updatedAt
  author {{ login }} repository {{ nameWithOwner }}
  comments(last: 100) {{ nodes {{ body createdAt author {{ login }} url }} }}
  reviews(last: 10) {{ nodes {{ body submittedAt author {{ login }} url }} }}
  activityReviews: reviews(last: 100) {{ nodes {{ submittedAt author {{ login }} }} }}
  reviewRequests(first: 100) {{ nodes {{ requestedReviewer {{ ... on User {{ login }} }} }} }}
  reviewThreads(first: {PREVIEW_THREAD_LIMIT}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ comments(last: 10) {{ nodes {{ body path createdAt author {{ login }} url }} }} }} }}
  commits(last: 1) {{ nodes {{ commit {{ statusCheckRollup {{ state }} }} }} }} }}"""

MERGE_QUERY = """query($o: String!, $n: String!, $p: Int!) { repository(owner: $o, name: $n) { pullRequest(number: $p) {
  state isDraft title baseRefName headRefOid mergeable mergeStateStatus reviewDecision author { login }
  latestOpinionatedReviews(first: 50, writersOnly: true) { nodes { state author { login } commit { oid } } }
  reviewThreads(first: 100) { totalCount nodes { isResolved } }
  commits(last: 1) { nodes { commit { oid statusCheckRollup { state } } } } } } }"""
# Open pull requests of one opted-in repository with what automation decides on: the head, every review's commit,
# unresolved threads and the CI rollup of the head commit.
AUTO_QUERY = """query($o: String!, $n: String!, $f: Int!, $after: String) { repository(owner: $o, name: $n) {
  pullRequests(states: OPEN, first: $f, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
    pageInfo { hasNextPage endCursor } nodes {
    number title isDraft headRefOid author { login } reviewDecision
    reviews(last: 50) { nodes { state author { login } commit { oid } } }
    reviewThreads(first: 100) { totalCount nodes { isResolved } }
    commits(last: 1) { nodes { commit { oid statusCheckRollup { state } } } } } } } }"""
# The live state of one pull request, read just before a queued send is handed over.
AUTO_HEAD_QUERY = """query AutoHead($o: String!, $n: String!, $p: Int!) { repository(owner: $o, name: $n) {
  pullRequest(number: $p) { state headRefOid } } }"""
HEAD_RE = re.compile(r"^[0-9a-f]{40}$")
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MERGE_METHODS = ("squash", "merge", "rebase")


def _gate(id_: str, label: str, ok: bool, detail: str) -> dict:
    return {"id": id_, "label": label, "ok": bool(ok), "detail": "" if ok else detail}

Fetch = Callable[[str, str, dict, Optional[bytes]], tuple[int, dict, bytes]]


class GitHubError(Exception):
    pass


class GitHubTooLarge(GitHubError):
    """GitHub could not answer that much in one request (resource limit or time out)."""


# --------------------------------------------------------------------------- places and settings

def profile_home() -> Path:
    """The active profile's home, resolved on every call."""
    from hermes_constants import get_hermes_home
    return Path(get_hermes_home()).expanduser()


def root_home() -> Path:
    """The Hermes root home, derived from the active profile's home."""
    from hermes_constants import get_default_hermes_root
    return Path(get_default_hermes_root(home=profile_home())).expanduser()


def data_dir(conf: Optional[dict] = None) -> Path:
    """``ADVANCED_GITHUB_DIR`` (tests), else ``plugin-data/advanced-github`` in the active profile's home, or
    in the root home when the profile sets ``shared_mirror: true``."""
    if os.environ.get("ADVANCED_GITHUB_DIR"):
        return Path(os.environ["ADVANCED_GITHUB_DIR"])
    conf = settings() if conf is None else conf
    return (root_home() if conf.get("shared_mirror") is True else profile_home()) / "plugin-data" / PLUGIN


def settings() -> dict:
    """This plugin's settings from the active profile's config (read-only), over the defaults."""
    out = dict(DEFAULTS)
    try:
        from hermes_cli.config import load_config_readonly
        plugins = (load_config_readonly() or {}).get("plugins") or {}
        entry = ((plugins.get("entries") or {}) if isinstance(plugins, dict) else {}).get(PLUGIN) or {}
        given = entry.get("settings") if isinstance(entry, dict) else None
        if isinstance(given, dict):
            out.update({k: v for k, v in given.items() if k in DEFAULTS and v not in (None, "")})
    except Exception:
        pass
    return out


def card_updates_enabled(conf: dict, config: Optional[dict] = None) -> bool:
    """Only enable automatic card comments when Inbox is enabled in this profile."""
    if str(conf.get("card_updates") or "auto").strip().lower() != "auto":
        return False
    try:
        if config is None:
            from hermes_cli.config import load_config_readonly
            config = load_config_readonly() or {}
        plugins = config.get("plugins") or {}
        enabled = plugins.get("enabled") or []
        if isinstance(enabled, dict):
            return bool(enabled.get("advanced-inbox"))
        return isinstance(enabled, (list, tuple)) and "advanced-inbox" in enabled
    except Exception:
        return False


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return min(max(int(value), low), high)
    except (TypeError, ValueError):
        return default


def _nonneg_int(value: Any, high: int) -> int:
    if isinstance(value, (bool, float)):
        return 0
    try:
        return min(max(int(value), 0), high)
    except (TypeError, ValueError):
        return 0


def read_cleanup_config(conf: dict) -> tuple[int, int]:
    """``(max_age_days, max_items)`` for automatic local cleanup of read threads. ``0`` disables each limit."""
    return (_nonneg_int(conf.get("read_cleanup_max_age_days"), 3650),
            _nonneg_int(conf.get("read_cleanup_max_items"), 10000))


def _read_timestamp(row: dict) -> Optional[float]:
    """Effective timestamp of a read thread for retention: newest of ``last_read_at`` and ``updated_at``."""
    stamps = [float(row[k]) for k in ("last_read_at", "updated_at") if row.get(k) is not None]
    return max(stamps) if stamps else None


def _thread_sort_id(thread_id: Any) -> tuple[int, str]:
    text = str(thread_id or "")
    return (int(text) if text.isdigit() else 0, text)


def profile_setting(conf: dict, key: str) -> str:
    """A profile name from the settings, or the default when it is not a valid profile id."""
    value = str(conf.get(key) or "").strip()
    return value if PROFILE_RE.match(value) else str(DEFAULTS[key])


def review_modes(conf: dict) -> dict:
    """``{"own": mode, "outside": mode}`` for the review buttons; anything unknown is the default, ``post``."""
    def one(key: str) -> str:
        value = str(conf.get(key) or "").strip().lower()
        return value if value in REVIEW_MODES else str(DEFAULTS[key])

    return {"own": one("own_repo_review"), "outside": one("outside_repo_review")}


def review_account(conf: dict) -> str:
    """This profile's default reviewer login from the settings, or ``""`` when unset or not a valid login."""
    value = str(conf.get("review_account") or "").strip()
    return value if LOGIN_RE.match(value) else ""


def review_logins(conf: dict) -> list:
    """The reviewer logins configured for this profile, default first, valid and unique (case-insensitive).
    ``review_accounts`` may be a list or a comma or space separated string. At most 8."""
    raw = conf.get("review_accounts")
    extra = raw if isinstance(raw, (list, tuple)) else re.split(r"[,\s]+", str(raw or ""))
    out, seen = [], set()
    for value in [review_account(conf)] + [str(v).strip() for v in extra]:
        if value and LOGIN_RE.match(value) and value.lower() not in seen:
            seen.add(value.lower())
            out.append(value)
    return out[:8]


def _tokens(raw: Any) -> list:
    return [str(v).strip() for v in (raw if isinstance(raw, (list, tuple)) else re.split(r"[,\s;]+", str(raw or ""))) if str(v).strip()]


def auto_config(conf: dict) -> dict:
    """Per repository automation from ``auto_repos`` (``owner/repo:step+step``, steps ``review``, ``own-review``,
    ``work``, ``merge``) minus ``auto_paused`` (``owner/repo`` for every step, or ``owner/repo:step``). Keyed by the
    lower-cased repository. Nothing listed means nothing runs. ``own-review`` (this plugin is the runner) replaces
    ``review`` (the existing scheduled review is the runner and the plugin only watches it): never both."""
    out: dict = {}
    for token in _tokens(conf.get("auto_repos")):
        repo, _, rest = token.partition(":")
        steps = [s for s in re.split(r"[+|]", rest) if s in AUTO_STEPS]
        if not REPO_RE.match(repo) or not steps:
            continue
        entry = out.setdefault(repo.lower(), {"repo": repo, "steps": [], "paused": set()})
        entry["steps"] += [s for s in steps if s not in entry["steps"]]
    for entry in out.values():
        if "own-review" in entry["steps"] and "review" in entry["steps"]:
            entry["steps"].remove("review")
    for token in _tokens(conf.get("auto_paused")):
        repo, _, rest = token.partition(":")
        entry = out.get(repo.lower())
        if entry:
            entry["paused"] |= {s for s in re.split(r"[+|]", rest) if s in AUTO_STEPS} if rest else set(AUTO_STEPS)
    return out


def auto_active(entry: dict) -> list:
    """The enabled steps of one repository that are not paused. Pausing ``review`` pauses ``own-review`` too."""
    paused = set(entry.get("paused") or ())
    return [s for s in entry.get("steps") or [] if s not in paused and not (s == "own-review" and "review" in paused)]


def auto_work_rounds(conf: dict) -> int:
    return _int(conf.get("auto_work_rounds"), 3, 1, 10)


def ignored_repositories(conf: dict) -> set[str]:
    """Configured ``owner/repo`` names, normalized for case and whitespace."""
    raw = conf.get("ignored_repositories")
    values = raw if isinstance(raw, (list, tuple, set)) else re.split(r"[,\s]+", str(raw or ""))
    return {value.strip().lower() for value in values if isinstance(value, str) and value.strip()}


def is_ignored_repo(conf: dict, repo: Any) -> bool:
    """Whether ``repo`` is hidden by this profile's opt-in ignore list."""
    return str(repo or "").strip().lower() in ignored_repositories(conf)


def profile_name() -> str:
    """The active profile's name (``default`` for the root home), resolved on every call."""
    home = profile_home()
    return home.name if home.parent.name == "profiles" else "default"


# --------------------------------------------------------------------------- where a pull request came from

def origins_path() -> Path:
    """The active profile's ``origins.db``; ``shared_mirror: true`` opts into the root-home store.

    ``ADVANCED_GITHUB_DIR`` (tests) overrides the folder. Settings and profile home are resolved per call,
    including from hooks running in another profile's scope.
    """
    if os.environ.get("ADVANCED_GITHUB_DIR"):
        return Path(os.environ["ADVANCED_GITHUB_DIR"]) / "origins.db"
    return data_dir(settings()) / "origins.db"


def pr_created_by(tool_name: Any, args: Any, result: Any, status: Any = None, error_type: Any = None) -> Optional[tuple]:
    """``(repo, number)`` when a finished tool call opened a pull request, else ``None``. Only a terminal command
    running ``gh pr create``, or a pull-request-create tool, counts, and only when it succeeded and printed the
    new pull request's URL (a refusal that names an existing one is not a creation)."""
    if error_type or str(status or "").lower() in ("error", "blocked", "failed"):
        return None
    name = str(tool_name or "").lower()
    if name == "terminal":
        command = args.get("command") if isinstance(args, dict) else None
        if not isinstance(command, str) or "gh" not in command or not GH_PR_CREATE_RE.search(command):
            return None
    elif not ("create_pull_request" in name or "pull_request_create" in name):
        return None
    text = result if isinstance(result, str) else json.dumps(result, default=str) if result is not None else ""
    if "already exists" in text.lower():
        return None
    found = sorted(set(PR_URL_RE.findall(text)))
    # One distinct pull request URL or nothing: a chained command that also prints other URLs is not trusted.
    return (found[0][0], int(found[0][1])) if len(found) == 1 else None


class Origins:
    """Which Hermes session opened which pull request, and a short memory of requests just made. A separate file
    from the mirror (which is a cache that can be rebuilt): this is kept. Holds only the repository, number,
    session ids and profile name, never a command, a result or a token. The first session to record a pull request
    keeps it; a later mention never takes it over. Every method answers ``None``/``False`` rather than raising,
    so a damaged or missing file means "no origin known" (the legacy case), not an error."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else origins_path()

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        db.execute("CREATE TABLE IF NOT EXISTS origin(key TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
                   "conversation_id TEXT NOT NULL DEFAULT '', profile TEXT NOT NULL, created_at REAL NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS dispatch(key TEXT PRIMARY KEY, at REAL NOT NULL)")
        # Additive migration: preserve every existing session origin while attaching Kanban data.
        db.execute("BEGIN IMMEDIATE")
        try:
            columns = {row[1] for row in db.execute("PRAGMA table_info(origin)")}
            for name, declaration in (("card_id", "TEXT NOT NULL DEFAULT ''"), ("board", "TEXT NOT NULL DEFAULT ''"),
                                      ("card_profile", "TEXT NOT NULL DEFAULT ''")):
                if name not in columns:
                    db.execute(f"ALTER TABLE origin ADD COLUMN {name} {declaration}")
            db.execute("CREATE TABLE IF NOT EXISTS card_event (key TEXT PRIMARY KEY, snapshot TEXT NOT NULL, "
                       "reported TEXT NOT NULL DEFAULT '[]')")
            db.execute("CREATE TABLE IF NOT EXISTS card_batch (board TEXT NOT NULL, card_id TEXT NOT NULL, "
                       "profile TEXT NOT NULL, batch_id TEXT NOT NULL, events TEXT NOT NULL, PRIMARY KEY(board, card_id, profile))")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            db.close()
            raise
        return db

    def record(self, repo: Any, number: Any, session_id: Any, conversation_id: Any, profile: Any,
               now: Optional[float] = None) -> bool:
        """Remember the session that opened ``repo#number``. ``False`` when anything is invalid or already known."""
        try:
            repo, number, profile = str(repo or ""), int(number), str(profile or "")
        except (TypeError, ValueError):
            return False
        session_id, conversation_id = str(session_id or ""), str(conversation_id or "")
        if (not REPO_RE.match(repo) or number < 1 or not SESSION_RE.match(session_id) or not PROFILE_RE.match(profile)
                or (conversation_id and not SESSION_RE.match(conversation_id))):
            return False
        try:
            with closing(self._open()) as db:
                done = db.execute("INSERT OR IGNORE INTO origin(key,session_id,conversation_id,profile,created_at) VALUES(?, ?, ?, ?, ?)",
                                  (f"{repo}#{number}", session_id, conversation_id, profile,
                                   time.time() if now is None else now)).rowcount == 1
                # A linked card is durable state, not a disposable session origin.
                # Pruning it would orphan its event queue and silently stop updates.
                db.execute("DELETE FROM origin WHERE card_id='' AND key NOT IN "
                           "(SELECT key FROM origin WHERE card_id='' ORDER BY created_at DESC LIMIT ?)",
                           (ORIGIN_KEEP,))
                return done
        except (sqlite3.Error, OSError):
            return False

    def lookup(self, repo: str, number: int) -> Optional[dict]:
        """The recorded origin and optional Kanban card for ``repo#number``."""
        try:
            with closing(self._open()) as db:
                row = db.execute("SELECT session_id, conversation_id, profile FROM origin WHERE key=?",
                                 (f"{repo}#{int(number)}",)).fetchone()
        except (sqlite3.Error, OSError, TypeError, ValueError):
            return None
        if not row or not SESSION_RE.match(row[0] or "") or not PROFILE_RE.match(row[2] or ""):
            return None
        return {"session_id": row[0], "conversation_id": row[1] or "", "profile": row[2]}

    def link(self, repo: Any, number: Any, card_id: Any, board: Any = "", profile: Any = None) -> bool:
        """Attach or relink a valid PR to a card owned by the calling profile."""
        try:
            repo, number, card_id, board = str(repo or ""), int(number), str(card_id or ""), str(board or "default")
            profile = str(profile or profile_name())
            if (not REPO_RE.fullmatch(repo) or number < 1 or not re.fullmatch(r"t_[a-zA-Z0-9_-]{4,80}", card_id)
                    or not PROFILE_RE.fullmatch(profile) or not PROFILE_RE.fullmatch(board)):
                return False
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                key = f"{repo}#{number}"
                old = db.execute("SELECT board, card_id, card_profile FROM origin WHERE key=?", (key,)).fetchone()
                if old and old != (board, card_id, profile):
                    frozen = db.execute("SELECT events FROM card_batch WHERE board=? AND card_id=? AND profile=?", old).fetchone()
                    if frozen:
                        events = json.loads(frozen[0])
                        if not isinstance(events, list) or any(not isinstance(event, dict) or event.get("pr") == key for event in events):
                            # The old card may already have received this batch. Do not
                            # move or discard it until delivery has acknowledged it.
                            db.execute("ROLLBACK")
                            return False
                db.execute("INSERT OR IGNORE INTO origin(key,session_id,conversation_id,profile,created_at,card_id,board,card_profile) "
                           "VALUES(?, '', '', ?, ?, ?, ?, ?)", (key, profile, time.time(), card_id, board, profile))
                changed = db.execute("UPDATE origin SET card_id=?, board=?, card_profile=? WHERE key=?",
                                     (card_id, board, profile, key)).rowcount == 1
                db.execute("COMMIT")
                return changed
        except (sqlite3.Error, OSError, TypeError, ValueError):
            return False

    def event_snapshot(self, key: str) -> Optional[dict]:
        try:
            with closing(self._open()) as db:
                row = db.execute("SELECT snapshot FROM card_event WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None
        except (sqlite3.Error, OSError, ValueError, TypeError):
            return None

    def save_event_snapshot(self, key: str, snapshot: dict) -> bool:
        try:
            with closing(self._open()) as db:
                db.execute("INSERT OR REPLACE INTO card_event(key,snapshot,reported) VALUES(?,?,COALESCE((SELECT reported FROM card_event WHERE key=?),'[]'))",
                           (key, json.dumps(snapshot, sort_keys=True), key))
            return True
        except (sqlite3.Error, OSError, TypeError):
            return False

    def linked_cards(self, profile: str) -> list[tuple[str, str, str]]:
        """Return only links owned by the profile currently doing the polling."""
        if not PROFILE_RE.fullmatch(profile or ""):
            return []
        try:
            with closing(self._open()) as db:
                return db.execute("SELECT key, card_id, board FROM origin WHERE card_profile=? AND card_id != ''",
                                  (profile,)).fetchall()
        except (sqlite3.Error, OSError):
            return []

    def capture_card_events(self, key: str, snapshot: dict, login: str, reviewers: list[str],
                            profile: str = "") -> bool:
        """Atomically advance a linked PR snapshot and retain detected events for delivery.

        Serializing the comparison with the write prevents two pollers from recording
        the same transition from the same baseline. The first look is silent.
        """
        from . import card_events
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                linked = db.execute("SELECT card_profile FROM origin WHERE key=? AND card_id != ''", (key,)).fetchone()
                if not linked or (profile and linked[0] != profile):
                    db.execute("ROLLBACK")
                    return False
                row = db.execute("SELECT snapshot, reported FROM card_event WHERE key=?", (key,)).fetchone()
                previous = json.loads(row[0]) if row else None
                pending = json.loads(row[1]) if row else []
                observed_at = time.time()
                pending.extend({**event, "observed_at": observed_at}
                               for event in card_events.changes(previous, snapshot, login, reviewers))
                db.execute("INSERT OR REPLACE INTO card_event(key,snapshot,reported) VALUES(?,?,?)",
                           (key, json.dumps(snapshot, sort_keys=True), json.dumps(pending, sort_keys=True)))
                db.execute("COMMIT")
                return True
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
            return False

    def existing_card_batch(self, board: str, card_id: str, profile: str) -> Optional[dict]:
        """Read an unfinished batch without consuming any queued events."""
        try:
            with closing(self._open()) as db:
                row = db.execute("SELECT batch_id, events FROM card_batch WHERE board=? AND card_id=? AND profile=?",
                                 (board, card_id, profile)).fetchone()
            return {"id": row[0], "events": json.loads(row[1])} if row else None
        except (sqlite3.Error, OSError, ValueError, TypeError):
            return None

    def freeze_card_batch(self, board: str, card_id: str, profile: str) -> Optional[dict]:
        """Freeze one card's pending events before delivery, reusing an unfinished batch.

        Freezing and removing the pending events are one transaction. A retry must
        deliver the frozen batch before it consumes events captured later.
        """
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                existing = db.execute("SELECT batch_id, events FROM card_batch WHERE board=? AND card_id=? AND profile=?",
                                      (board, card_id, profile)).fetchone()
                if existing:
                    db.execute("COMMIT")
                    return {"id": existing[0], "events": json.loads(existing[1])}
                rows = db.execute("SELECT o.key, e.reported FROM origin o JOIN card_event e ON o.key=e.key "
                                  "WHERE o.board=? AND o.card_id=? AND o.card_profile=? ORDER BY o.key",
                                  (board, card_id, profile)).fetchall()
                batch = []
                for key, raw in rows:
                    events = json.loads(raw)
                    if not isinstance(events, list):
                        raise ValueError("invalid event queue")
                    batch.extend({"pr": key, **event} for event in events)
                result = None
                if batch:
                    import uuid
                    batch_id = uuid.uuid4().hex
                    db.execute("INSERT INTO card_batch VALUES(?,?,?,?,?)",
                               (board, card_id, profile, batch_id, json.dumps(batch, sort_keys=True)))
                    for key, _raw in rows:
                        db.execute("UPDATE card_event SET reported='[]' WHERE key=?", (key,))
                    result = {"id": batch_id, "events": batch}
                db.execute("COMMIT")
                return result
        except (sqlite3.Error, OSError, ValueError, TypeError):
            return None

    def return_card_batch(self, board: str, card_id: str, profile: str, batch_id: str) -> bool:
        """Return an unposted batch to its PR queues atomically, oldest events first.

        Caller must hold the delivery lock and establish that the marker is absent.
        Any missing or invalid queue leaves the complete batch intact.
        """
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT events FROM card_batch WHERE board=? AND card_id=? AND profile=? AND batch_id=?",
                                 (board, card_id, profile, batch_id)).fetchone()
                if not row:
                    db.execute("ROLLBACK")
                    return False
                events = json.loads(row[0])
                if not isinstance(events, list) or not events:
                    raise ValueError("invalid batch")
                grouped = {}
                for event in events:
                    if not isinstance(event, dict) or not isinstance(event.get("pr"), str):
                        raise ValueError("invalid batch event")
                    key = event["pr"]
                    grouped.setdefault(key, []).append({k: v for k, v in event.items() if k != "pr"})
                for key, pending in grouped.items():
                    current = db.execute("SELECT reported FROM card_event WHERE key=?", (key,)).fetchone()
                    if not current:
                        raise ValueError("missing event queue")
                    later = json.loads(current[0])
                    if not isinstance(later, list):
                        raise ValueError("invalid event queue")
                    db.execute("UPDATE card_event SET reported=? WHERE key=?",
                               (json.dumps(pending + later, sort_keys=True), key))
                db.execute("DELETE FROM card_batch WHERE board=? AND card_id=? AND profile=? AND batch_id=?",
                           (board, card_id, profile, batch_id))
                db.execute("COMMIT")
                return True
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
            return False

    def acknowledge_card_batch(self, board: str, card_id: str, profile: str, batch_id: str) -> bool:
        try:
            with closing(self._open()) as db:
                return db.execute("DELETE FROM card_batch WHERE board=? AND card_id=? AND profile=? AND batch_id=?",
                                  (board, card_id, profile, batch_id)).rowcount == 1
        except (sqlite3.Error, OSError):
            return False

    def claim(self, key: str, now: Optional[float] = None, window: int = DISPATCH_WINDOW) -> bool:
        """``False`` when the same request was made less than ``window`` seconds ago (a double click). A damaged
        file never blocks a request: it only stops the double-click guard."""
        now = time.time() if now is None else now
        try:
            with closing(self._open()) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT at FROM dispatch WHERE key=?", (key,)).fetchone()
                if row and 0 <= now - row[0] < window:
                    db.execute("ROLLBACK")
                    return False
                db.execute("DELETE FROM dispatch WHERE at < ?", (now - 86400,))
                db.execute("INSERT OR REPLACE INTO dispatch VALUES(?, ?)", (key, now))
                db.execute("COMMIT")
                return True
        except (sqlite3.Error, OSError):
            return True


# --------------------------------------------------------------------------- GitHub

def env_token() -> str:
    """``GITHUB_TOKEN`` for the active profile, through Hermes' scoped secret lookup (never another
    profile's value, never a file or another tool's login)."""
    try:
        from agent.secret_scope import get_secret
        return (get_secret("GITHUB_TOKEN") or "").strip()
    except Exception:
        return ""


def token(env: Optional[str] = None) -> str:
    """The profile's ``GITHUB_TOKEN``, or a clear error."""
    value = env_token() if env is None else env
    if not value:
        raise GitHubError("no GitHub token: set GITHUB_TOKEN for this profile "
                          "(hermes config set GITHUB_TOKEN, a classic token with notifications and repo).")
    return value


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    """Follow GitHub API redirects only when they stay on the request's exact origin."""

    @staticmethod
    def _origin(url: str) -> tuple[str, str, Optional[int]]:
        parsed = urllib.parse.urlsplit(url)
        return parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self._origin(req.full_url) != self._origin(newurl):
            raise GitHubError("GitHub refused a cross-origin redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_GITHUB_OPENER = urllib.request.build_opener(_SameOriginRedirect())


def _read_limited(response: Any) -> bytes:
    """The response body, refused past ``MAX_RESPONSE_BYTES`` so a bad answer cannot fill the gateway's memory."""
    raw = response.read(MAX_RESPONSE_BYTES + 1) or b""
    if len(raw) > MAX_RESPONSE_BYTES:
        raise GitHubError("GitHub sent a response that is too large.")
    return raw


def http_fetch(method: str, url: str, headers: dict, body: Optional[bytes] = None) -> tuple[int, dict, bytes]:
    """One HTTPS request; refuse redirects that could send GitHub credentials to another origin."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with _GITHUB_OPENER.open(req, timeout=20) as res:
            return res.status, {k.lower(): v for k, v in res.headers.items()}, _read_limited(res)
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, _read_limited(exc)
    except GitHubError:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise GitHubError(f"GitHub unreachable: {exc}")


def html_url(subject: dict, repo: dict) -> str:
    """The page to open for a thread. The API gives API URLs (or none, for CI and some alerts)."""
    url = str(subject.get("url") or "")
    m = re.match(r"^https://api\.github\.com/repos/([^/]+/[^/]+)/(issues|pulls|commits|releases)/([^/?#]+)", url)
    base = str(repo.get("html_url") or f"https://github.com/{repo.get('full_name', '')}")
    if m:
        kind = {"pulls": "pull", "issues": "issues", "commits": "commit", "releases": "releases"}[m.group(2)]
        if kind == "releases":
            return f"https://github.com/{m.group(1)}/releases"
        return f"https://github.com/{m.group(1)}/{kind}/{m.group(3)}"
    return {"CheckSuite": f"{base}/actions", "Discussion": f"{base}/discussions",
            "RepositoryVulnerabilityAlert": f"{base}/security/dependabot",
            "RepositoryDependabotAlertsThread": f"{base}/security/dependabot"}.get(subject.get("type"), base)


def _ts(value: Any) -> Optional[float]:
    if not value:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def thread_row(n: dict) -> dict:
    repo, subject = n.get("repository") or {}, n.get("subject") or {}
    latest = subject.get("latest_comment_url") or ""
    return {"id": str(n.get("id")), "repo": repo.get("full_name") or "", "type": subject.get("type") or "",
            "title": (subject.get("title") or "")[:300], "reason": n.get("reason") or "",
            "unread": 1 if n.get("unread") else 0, "updated_at": _ts(n.get("updated_at")),
            "last_read_at": _ts(n.get("last_read_at")), "url": html_url(subject, repo),
            "api_url": subject.get("url") or "",
            # The latest activity is a comment when it points somewhere other than the subject itself.
            "comment_url": latest if latest and latest != subject.get("url") else "",
            "private": 1 if repo.get("private") else 0, "source": "GitHub"}


HIDE_SIGNALS = ("ci", "review", "review_requested")


def pr_unhide_reasons(old: Optional[dict], current: dict, login: Optional[str]) -> list[str]:
    """Compare persisted snapshots, requiring an identity only for author signals."""
    if not old:
        return []
    me = (login or "").casefold()

    def changed(field: str) -> bool:
        if not me:
            return False
        before = old.get(field) or {}
        updated = old.get("updated_at") or 0
        for author, timestamp in (current.get(field) or {}).items():
            when = _ts(timestamp) or 0
            if author.casefold() == me or when <= (_ts(before.get(author)) or 0):
                continue
            # Activity can be old yet first seen now (a migrated row, a thread page that failed), so it must
            # also be later than the pull request's own last update when it was hidden. GitHub stamps that
            # update with the event's second, so where activity was recorded, another event in it is new.
            if when > updated or (before and when == updated):
                return True
        return False

    reasons = []
    if changed("activity"):
        reasons.append("activity")
    if old.get("review") != current.get("review"):
        reasons.append("review_decision")
    if not old.get("review_requested") and current.get("review_requested"):
        reasons.append("review_requested")
    if old.get("ci") != "failure" and current.get("ci") == "failure":
        reasons.append("ci_failure")
    return reasons


def pr_row(node: dict) -> Optional[dict]:
    if not isinstance(node, dict) or not node.get("number") or not node.get("repository"):
        return None
    commits = ((node.get("commits") or {}).get("nodes") or [{}])
    rollup = (((commits[-1] or {}).get("commit") or {}).get("statusCheckRollup") or {}).get("state")
    repo = node["repository"]["nameWithOwner"]
    comments = []
    activity, reviews = {}, {}

    def record(item, date, destination):
        author = ((item.get("author") or {}).get("login") or "").casefold()
        timestamp = item.get(date)
        if author and _ts(timestamp) and (_ts(timestamp) or 0) > (_ts(destination.get(author)) or 0):
            destination[author] = timestamp

    for item in ((node.get("comments") or {}).get("nodes") or []):
        if item:
            record(item, "createdAt", activity)
        if item and str(item.get("body") or "").strip():
            comments.append({"kind": "conversation", "body": str(item.get("body") or "").strip()[:PREVIEW_BODY_CHARS], "created_at": item.get("createdAt"),
                             "author": ((item.get("author") or {}).get("login") or "Unknown"), "url": item.get("url") or ""})
    for review in ((node.get("activityReviews") or node.get("reviews") or {}).get("nodes") or []):
        if review:
            record(review, "submittedAt", activity)
            record(review, "submittedAt", reviews)
    for review in ((node.get("reviews") or {}).get("nodes") or []):
        if review and str(review.get("body") or "").strip():
            comments.append({"kind": "review", "body": str(review.get("body") or "").strip()[:PREVIEW_BODY_CHARS], "created_at": review.get("submittedAt"),
                             "author": ((review.get("author") or {}).get("login") or "Unknown"), "url": review.get("url") or ""})
    # Review threads span every review, unlike reviews(last: 1). Use the newest
    # comment in each thread so an older review's recent reply can be previewed.
    for thread in ((node.get("reviewThreads") or {}).get("nodes") or []):
        items = ((thread or {}).get("comments") or {}).get("nodes") or []
        for entry in items:
            if entry:
                record(entry, "createdAt", activity)
        item = items[-1] if items else None
        if item and str(item.get("body") or "").strip():
            comments.append({"kind": "inline", "body": str(item.get("body") or "").strip()[:PREVIEW_BODY_CHARS], "created_at": item.get("createdAt"),
                             "author": ((item.get("author") or {}).get("login") or "Unknown"), "url": item.get("url") or "",
                             "path": item.get("path") or ""})
    comments.sort(key=lambda c: _ts(c.get("created_at")) or 0, reverse=True)
    return {"key": f"{repo}#{node['number']}", "repo": repo, "number": int(node["number"]),
            "title": (node.get("title") or "")[:300], "url": node.get("url") or "",
            "author": (node.get("author") or {}).get("login") or "", "state": (node.get("state") or "").lower(),
            "draft": 1 if node.get("isDraft") else 0, "ci": CI.get(str(rollup or ""), ""),
            "review": (node.get("reviewDecision") or "").lower(), "updated_at": _ts(node.get("updatedAt")),
            "unhide_snapshot": json.dumps({"activity": activity, "reviews": reviews}),
            "comments": json.dumps(comments[:5], ensure_ascii=False), "comments_updated_at": _ts(node.get("updatedAt"))}


def complete_review_threads(node: dict, fetch_page) -> dict:
    """Append all review-thread pages so a recent reply on an old thread can win preview selection."""
    connection = node.get("reviewThreads") or {}
    threads = list(connection.get("nodes") or [])
    page_info = connection.get("pageInfo") or {}
    cursor = page_info.get("endCursor")
    while page_info.get("hasNextPage") and cursor:
        connection = fetch_page(cursor) or {}
        threads.extend(connection.get("nodes") or [])
        page_info = connection.get("pageInfo") or {}
        cursor = page_info.get("endCursor")
    node["reviewThreads"] = {"nodes": threads}
    return node


def comment_key_of(api_url: str) -> str:
    m = PR_API_RE.fullmatch(api_url or "") or ISSUE_API_RE.fullmatch(api_url or "")
    return f"{m.group(1)}/{m.group(2)}#{m.group(3)}" if m else ""


def categories(t: dict, prs: dict) -> list[str]:
    """Which inbox categories a thread belongs to (``all`` always)."""
    out = ["all"]
    if t["type"] == "Issue":
        out.append("issues")
    if t["type"] == "PullRequest":
        ci = (prs.get(t.get("pr_key") or "") or {}).get("ci")
        if ci == "success":
            out.append("green")
        elif ci == "failure":
            out.append("red")
    if t.get("source") == "Gitea" and t["type"] == "WorkflowRun":
        if t.get("reason") == "success":
            out.append("green")
        elif t.get("reason") in ("failure", "timed_out", "action_required"):
            out.append("red")
    if t.get("comment_url") or t["reason"] in ("comment", "mention", "team_mention"):
        out.append("comments")
    return out


def pr_key_of(api_url: str) -> str:
    m = PR_API_RE.match(api_url or "")
    return f"{m.group(1)}/{m.group(2)}#{m.group(3)}" if m else ""


def gitea_pr_key(t: dict) -> str:
    """``gitea:owner/repo#N`` for a Gitea row about a pull request (its notification or an Actions run), else ``""``."""
    if t.get("source") != "Gitea" or t.get("type") not in ("Pull", "WorkflowRun"):
        return ""
    match = GITEA_PR_RE.search(t.get("api_url") or "")
    return f"gitea:{match.group(1)}#{int(match.group(2))}" if match else ""


def thread_pr_key(t: dict) -> str:
    """The key a thread's pull request is hidden under, whichever service it is from."""
    return gitea_pr_key(t) or pr_key_of(t.get("api_url") or "")


# --------------------------------------------------------------------------- the mirror

def credential_mark(*parts: str) -> str:
    """A short one-way mark of a service and its token, kept beside a cached login so a changed token is
    noticed and the account is looked up again. It cannot be turned back into the token."""
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


class Mirror:
    """The local copy of the inbox and pull requests, plus the calls that change them on GitHub."""

    def __init__(self, path: Optional[Path] = None, fetch: Fetch = http_fetch,
                 clock: Callable[[], float] = time.time, conf: Optional[dict] = None):
        self.conf = conf if conf is not None else settings()
        self.path = Path(path or data_dir(self.conf)) / "github.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fetch, self.clock = fetch, clock
        self.env_token = env_token()  # read here, in the profile's scope, not in a worker thread
        self.gitea_token = gitea.secret() if self.conf.get("gitea_api_url") and self.conf.get("gitea_web_url") else ""
        self.db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);")
        self.db.executescript(SCHEMA)
        # Shared mirrors may be opened by several profiles at once. Serialize the
        # schema check and migration so a second opener observes the new column.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            added = False
            for table, wanted in ADDED_COLUMNS.items():
                present = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
                for column in wanted.keys() - present:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {wanted[column]}")
                    added = added or table != "pr_visibility"
            if added:  # the next poll reads everything again, so the new columns are filled in
                self.set_meta(modified="", last_full=0, prs_at=0)
            self.set_meta(schema=SCHEMA_VERSION)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Mirror":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ meta

    def meta(self, key: str, default: str = "") -> str:
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return r[0] if r else default

    def set_meta(self, **values: Any) -> None:
        for k, v in values.items():
            self.db.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (k, "" if v is None else str(v)))

    def _f(self, key: str) -> float:
        try:
            return float(self.meta(key) or 0)
        except ValueError:
            return 0.0

    def sources(self) -> list[dict]:
        """Each service this inbox reads, with its host and the account its token belongs to."""
        out = [{"service": "GitHub", "host": "github.com", "account": self.meta("login") or None}]
        web = str(self.conf.get("gitea_web_url") or "").strip()
        if web and str(self.conf.get("gitea_api_url") or "").strip() and self.gitea_token:
            out.append({"service": "Gitea", "host": urllib.parse.urlsplit(web).netloc or web,
                        "account": self.meta("gitea_login") or None})
        return out

    def status(self) -> dict:
        return {"last_poll": self._f("last_poll") or None, "last_ok": self._f("last_ok") or None,
                "sources": self.sources(),
                "error": self.meta("error") or self.meta("gitea_error") or None, "login": self.meta("login") or None,
                "interval": int(self._f("interval") or MIN_POLL), "prs_at": self._f("prs_at") or None}

    # ------------------------------------------------------------------ requests

    def _call(self, method: str, path: str, *, headers: Optional[dict] = None,
              body: Optional[dict] = None) -> tuple[int, dict, Any]:
        h = {"Authorization": f"Bearer {token(env=self.env_token)}",
             "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
             "User-Agent": "hermes-advanced-github"}
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h["Content-Type"] = "application/json"
        status, rh, raw = self.fetch(method, API + path, h, data)
        if status == 401:
            raise GitHubError("GitHub refused the token (401). Set a valid GITHUB_TOKEN for this profile.")
        if status == 403 and rh.get("x-ratelimit-remaining") == "0":
            raise GitHubError("GitHub rate limit reached; the next poll waits for the reset.")
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        if status in (502, 504) and path == "/graphql":  # how GitHub answers a query it could not finish in time
            raise GitHubTooLarge(f"GitHub POST /graphql: {status}")
        if status >= 400:
            msg = (parsed or {}).get("message") if isinstance(parsed, dict) else ""
            raise GitHubError(f"GitHub {method} {path.split('?')[0]}: {status} {msg or ''}".strip())
        return status, rh, parsed

    def _graphql(self, query: str, variables: dict) -> dict:
        _, _, out = self._call("POST", "/graphql", body={"query": query, "variables": variables})
        out = out if isinstance(out, dict) else {}
        errors = [e if isinstance(e, dict) else {} for e in out.get("errors") or []]
        # An error about something this token cannot see leaves the rest of the answer whole. Any other error means
        # the answer is incomplete, and using it would empty the mirror or pass a check on a missing value.
        broken = [e for e in errors if e.get("type") not in UNSEEN_ERRORS]
        data = out.get("data")
        if broken or not isinstance(data, dict):
            msg = "; ".join(dict.fromkeys(str(e.get("message")) for e in broken or errors))[:300]
            large = any(e.get("type") in LIMIT_ERRORS or "timeout" in str(e.get("message")).lower() for e in broken)
            raise (GitHubTooLarge if large else GitHubError)(f"GitHub GraphQL: {msg or 'no data'}")
        return data

    # ------------------------------------------------------------------ polling

    def due(self) -> bool:
        wait = max(MIN_POLL, _int(self.conf.get("poll_seconds"), MIN_POLL, MIN_POLL, 3600),
                   int(self._f("interval") or MIN_POLL))
        return self.clock() - self._f("last_poll") >= wait

    def poll(self, force: bool = False) -> str:
        """``skipped`` (not due), ``unchanged`` or ``changed``. Raises GitHubError (also kept in meta for the
        page). Claims the slot first, so two processes never poll together."""
        now = self.clock()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if not force and not self.due():
                self.db.execute("COMMIT")
                return "skipped"
            self.set_meta(last_poll=now)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        try:
            before = self._signature()
            inbox = self._poll_inbox(now, force)
            self.cleanup_read_threads(now)
            if inbox == "changed" or force or now - self._f("prs_at") >= PR_EVERY:
                self._poll_prs(now)
            api_url = str(self.conf.get("gitea_api_url") or "").strip()
            web_url = str(self.conf.get("gitea_web_url") or "").strip()
            if api_url and web_url and self.gitea_token:
                mark = credential_mark(api_url, self.gitea_token)
                if self.meta("gitea_login_for") != mark:
                    # First poll, or the URL or token changed. Forget the cached account before anything can
                    # fail, so a poll that errors never leaves the previous token's account on the page.
                    self.set_meta(gitea_login="", gitea_login_for="")
                try:
                    rows = gitea.poll(api_url, web_url, self.gitea_token)
                    self._replace_source("Gitea", rows)
                    self.set_meta(gitea_error="")
                    if self.meta("gitea_login_for") != mark:
                        try:  # shown on the page only; a failure here never fails the poll
                            self.set_meta(gitea_login=gitea.login(api_url, self.gitea_token), gitea_login_for=mark)
                        except gitea.GiteaError:
                            pass
                    self._check_hidden_gitea(api_url)
                except gitea.GiteaError as exc:
                    self.set_meta(gitea_error=str(exc))
            else:
                self._replace_source("Gitea", [])
                self.set_meta(gitea_error="", gitea_login="", gitea_login_for="")
        except GitHubError as exc:
            self.set_meta(error=str(exc))
            raise
        self.set_meta(error="", last_ok=now)
        return "changed" if self._signature() != before else "unchanged"

    def _check_hidden_gitea(self, api_url: str) -> None:
        """Ask Gitea about pull requests that are hidden right now, ``GITEA_HIDDEN_PER_POLL`` at a time, the ones
        waiting longest first. A check that fails changes nothing and is repeated on a later turn."""
        login = self.meta("gitea_login")
        if not login:  # without it the user's own activity cannot be told from anyone else's
            return
        due = self.db.execute("SELECT key, snapshot FROM pr_visibility WHERE key LIKE 'gitea:%' "
                              "ORDER BY checked, key LIMIT ?", (GITEA_HIDDEN_PER_POLL,)).fetchall()
        for hide in due:
            key, stored = hide["key"], hide["snapshot"]
            self.db.execute("UPDATE pr_visibility SET checked=(SELECT MAX(checked) FROM pr_visibility) + 1 "
                            "WHERE key=?", (key,))
            repo, _, number = key.removeprefix("gitea:").rpartition("#")
            try:
                baseline = json.loads(stored)
                since = float(baseline["updated_at"])
                seen = gitea.pull_signals(api_url, repo, int(number), self.gitea_token, login, since,
                                          baseline.get("review_comments"))
            except (gitea.GiteaError, ValueError, TypeError, KeyError, AttributeError) as exc:
                # Said on the page: a token that lacks a scope would otherwise leave it hidden without a word.
                self.set_meta(gitea_error=f"Hidden pull request {repo}#{number} could not be checked: {exc}"[:300])
                continue
            # ``snapshot=?``: a hide undone, made again or checked by another poll meanwhile is left alone.
            if seen["state"] != "open":
                self.db.execute("DELETE FROM pr_visibility WHERE key=? AND snapshot=?", (key, stored))
                continue
            current = {field: seen[field] for field in ("activity", *HIDE_SIGNALS)}
            old = baseline
            if not baseline.get("checked"):
                # First look since the hide: nothing was stored from Gitea yet, so what is dated after it is news.
                old = {"activity": {}, "updated_at": since - 1,
                       "review": seen["review_at_hide"],
                       "ci": "failure" if baseline.get("ci") == "failure" or 0 < seen["ci_failed_at"] < int(since) else ""}
                current["activity"] = {a: t for a, t in seen["activity"].items() if (_ts(t) or 0) >= int(since)}
            # Only a request dated before the hide was already there. Judged on every check, so one withdrawn and
            # made again between two checks is news too.
            old = {**old, "review_requested": seen["review_requested"] and 0 < seen["requested_at"] < int(since)}
            if pr_unhide_reasons(old, current, login):
                self.db.execute("DELETE FROM pr_visibility WHERE key=? AND snapshot=?", (key, stored))
                continue
            activity = {**(baseline.get("activity") or {}), **seen["activity"]}
            self.db.execute("UPDATE pr_visibility SET snapshot=? WHERE key=? AND snapshot=?", (json.dumps({
                **baseline, **current, "activity": activity, "review_comments": seen["review_comments"],
                "checked": True}), key, stored))

    def _poll_inbox(self, now: float, force: bool) -> str:
        mark = credential_mark("github", self.env_token or "")
        if not self.meta("login") or self.meta("login_for") != mark:  # first poll, or the token changed
            _, _, me = self._call("GET", "/user")
            self.set_meta(login=(me or {}).get("login") or "", login_for=mark)
        headers = {}
        conditional = bool(not force and self.meta("modified") and now - self._f("last_full") < FULL_EVERY)
        if conditional:
            headers["If-Modified-Since"] = self.meta("modified")
        cap = _int(self.conf.get("max_threads"), 100, PAGE, 1000)
        rows, modified, page = [], "", 1
        while len(rows) < cap:
            # ``is_done=false``: with ``all=true`` alone GitHub also returns every notification already marked
            # Done, so a thread marked Done here (or anywhere) would come back on the next full refresh.
            status, rh, data = self._call("GET", f"/notifications?all=true&is_done=false&per_page={PAGE}&page={page}",
                                          headers=headers if page == 1 else None)
            if page == 1:
                if rh.get("x-poll-interval"):
                    self.set_meta(interval=_int(rh["x-poll-interval"], MIN_POLL, MIN_POLL, 3600))
                if status == 304:
                    return "unchanged"
                modified = rh.get("last-modified") or formatdate(now, usegmt=True)
            batch = data if isinstance(data, list) else []
            rows += [thread_row(n) for n in batch]
            if len(batch) < PAGE or 'rel="next"' not in (rh.get("link") or ""):
                break
            page += 1
        self._replace_source("GitHub", rows[:cap])
        self.set_meta(modified=modified, last_full=self._f("last_full") if conditional else now)
        return "changed"

    def _start_pr_poll(self) -> int:
        """The next poll number. Polls can overlap (a forced refresh, another profile) and the user can hide a
        pull request while one is in flight, so order is decided by these numbers, never by comparing contents."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            number = int(self._f("pr_poll_started")) + 1
            self.set_meta(pr_poll_started=number)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return number

    def _poll_prs(self, now: float) -> None:
        """State, CI and review for the inbox's pull requests and the owner's open ones, in batches."""
        poll_number = self._start_pr_poll()
        wanted = []
        for r in self.db.execute("SELECT api_url FROM thread WHERE type='PullRequest'"):
            m = PR_API_RE.match(r["api_url"] or "")
            if m and (m.group(1), m.group(2), int(m.group(3))) not in wanted:
                wanted.append((m.group(1), m.group(2), int(m.group(3))))
        inbox_wanted = set(wanted)
        # Include hidden PRs even when they have fallen outside search windows.
        # Reuse the same batched queries as inbox PRs rather than a new request type.
        hidden_groups = {}
        for r in self.db.execute("SELECT p.key, p.repo, p.number, p.mine, p.in_my_repos FROM pr p JOIN pr_visibility v ON v.key=p.key"):
            if REPO_RE.fullmatch(r["repo"] or ""):
                owner, name = r["repo"].split("/", 1)
                item = (owner, name, int(r["number"]))
                hidden_groups[r["key"]] = {"mine": r["mine"], "in_my_repos": r["in_my_repos"]}
                if item not in wanted:
                    wanted.append(item)
        found: dict[str, dict] = {}
        previous_prs = {r["key"]: dict(r) for r in self.db.execute("SELECT key, updated_at, comments, comments_updated_at, unhide_snapshot FROM pr")}
        completed: dict[str, dict] = {}
        login = self.meta("login")
        open_prs = "is:pr is:open archived:false"
        searches = {"mine": f"{open_prs} author:@me", "review": f"{open_prs} review-requested:@me"}
        if login:  # pull requests other people opened in the owner's own repositories
            searches["owned"] = f"{open_prs} user:{login} -author:@me"

        def prepare_pr(node: Optional[dict]) -> Optional[dict]:
            if not isinstance(node, dict):
                return None
            key = f"{((node.get('repository') or {}).get('nameWithOwner') or '')}#{node.get('number')}"
            if key in completed:
                return completed[key]
            old = previous_prs.get(key)
            requested = bool(login and any(
                (((item or {}).get("requestedReviewer") or {}).get("login") or "").casefold() == login.casefold()
                for item in ((node.get("reviewRequests") or {}).get("nodes") or [])
            ))
            current_updated = _ts(node.get("updatedAt"))
            if old and old.get("updated_at") == current_updated and old.get("comments_updated_at") == current_updated:
                row = pr_row(node)
                if row:
                    if requested:  # the search also finds team requests, so never overrule it with a 0
                        row["review_requested"] = 1
                    row["comments"] = old.get("comments") or "[]"
                    row["comments_updated_at"] = old["comments_updated_at"]
                    # The preview can be cached, but the activity query is fresh even
                    # when updatedAt is unchanged (for example a new review). Keep
                    # older paginated thread activity while incorporating fresh data.
                    try:
                        prior = json.loads(old.get("unhide_snapshot") or "{}")
                        fresh = json.loads(row["unhide_snapshot"])
                        for field in ("activity", "reviews"):
                            merged = dict(prior.get(field) or {})
                            for author, timestamp in (fresh.get(field) or {}).items():
                                if (_ts(timestamp) or 0) > (_ts(merged.get(author)) or 0):
                                    merged[author] = timestamp
                            fresh[field] = merged
                        row["unhide_snapshot"] = json.dumps(fresh)
                    except (ValueError, TypeError, AttributeError):
                        pass  # retain the freshly parsed activity
                    completed[key] = row
                return row
            incomplete = False
            initial = node.get("reviewThreads") or {}
            page_info = initial.get("pageInfo") or {}
            if page_info.get("hasNextPage") and page_info.get("endCursor"):
                repo = (node.get("repository") or {}).get("nameWithOwner") or ""
                owner, name = repo.split("/", 1)
                number = int(node["number"])

                def fetch_page(cursor: str) -> dict:
                    query = """query($o: String!, $n: String!, $p: Int!, $after: String!) {
                      repository(owner: $o, name: $n) { pullRequest(number: $p) {
                        reviewThreads(first: 100, after: $after) { pageInfo { hasNextPage endCursor }
                          nodes { comments(last: 10) { nodes { body path createdAt author { login } url } } } }
                      } }
                    }"""
                    data = self._graphql(query, {"o": owner, "n": name, "p": number, "after": cursor})
                    return (((data.get("repository") or {}).get("pullRequest") or {}).get("reviewThreads") or {})

                try:
                    complete_review_threads(node, fetch_page)
                except GitHubError:
                    incomplete = True  # keep the pull request itself; its preview is retried next refresh
            row = pr_row(node)
            if row:
                if requested:
                    row["review_requested"] = 1
                if incomplete:
                    row["comments_updated_at"] = 0
                completed[key] = row
            return row

        # Both the searches and the looked up pull requests are read ``size`` at a time. GitHub cuts a large answer
        # short (a resource limit) or gives up on it (502), so a request that fails that way is asked again smaller.
        size = PR_PAGE
        open_searches = {label: (None, 0) for label in searches}  # label: (cursor, pull requests read)
        todo = list(wanted)
        first = True
        while first or open_searches or todo:
            first = False
            decl, parts, variables = [], [], {}
            for label, (cursor, read) in open_searches.items():
                after = ""
                decl.append(f"$q_{label}: String!")
                variables[f"q_{label}"] = searches[label]
                if cursor:
                    decl.append(f"$c_{label}: String!")
                    variables[f"c_{label}"] = cursor
                    after = f", after: $c_{label}"
                parts.append(f"{label}: search(query: $q_{label}, type: ISSUE, first: {min(size, SEARCH_LIMIT - read)}{after}) "
                             "{ pageInfo { hasNextPage endCursor } nodes { ...P } }")
            chunk = todo[:size]
            for i, (owner, name, number) in enumerate(chunk):
                decl.append(f"$o{i}: String!, $n{i}: String!, $p{i}: Int!")
                parts.append(f"t{i}: repository(owner: $o{i}, name: $n{i}) {{ pullRequest(number: $p{i}) {{ ...P }} }}")
                variables.update({f"o{i}": owner, f"n{i}": name, f"p{i}": number})
            if not parts:
                break
            query = f"query({', '.join(decl)}) {{ {' '.join(parts)} }}\n{PR_FIELDS}"
            try:
                data = self._graphql(query, variables)
            except GitHubTooLarge:
                if size <= MIN_PAGE:
                    raise  # nothing is replaced: the mirror keeps what it last read whole
                size, first = max(MIN_PAGE, size // 2), True
                continue
            todo = todo[len(chunk):]
            for i in range(len(chunk)):
                row = prepare_pr(((data.get(f"t{i}") or {}).get("pullRequest")))
                if row:
                    extra = {"in_inbox": 1} if chunk[i] in inbox_wanted else {}
                    found[row["key"]] = {**hidden_groups.get(row["key"], {}), **found.get(row["key"], {}), **row, **extra}
            for label, flag in (("mine", "mine"), ("review", "review_requested"), ("owned", "in_my_repos")):
                if label not in open_searches:
                    continue
                answer = data.get(label) or {}
                nodes = answer.get("nodes") or []
                for node in nodes:
                    row = prepare_pr(node)
                    if row:
                        found[row["key"]] = {**found.get(row["key"], {}), **row, flag: 1}
                page = answer.get("pageInfo") or {}
                read = open_searches[label][1] + len(nodes)
                if page.get("hasNextPage") and page.get("endCursor") and nodes and read < SEARCH_LIMIT:
                    open_searches[label] = (page["endCursor"], read)
                else:
                    del open_searches[label]
        rows = [{"mine": 0, "review_requested": 0, "in_inbox": 0, "in_my_repos": 0, **r} for r in found.values()]
        self._replace("pr", rows, poll_number=poll_number)
        self.set_meta(prs_at=now)
        try:
            self._poll_issue_previews()
        except GitHubError:
            pass  # optional text: never fails the refresh, and unmarked rows are retried next time

    def _poll_issue_previews(self) -> None:
        """Latest comment for issue notifications whose stored preview is missing or older than the thread."""
        stale = []
        for row in self.db.execute("SELECT id, api_url, updated_at FROM thread WHERE source='GitHub' AND type='Issue' "
                                   "AND (comment_preview_updated_at IS NULL OR comment_preview_updated_at != updated_at)"):
            match = ISSUE_API_RE.fullmatch(row["api_url"] or "")
            if match:
                stale.append((row["id"], match.group(1), match.group(2), int(match.group(3)), row["updated_at"]))
        for start in range(0, len(stale), PR_BATCH):
            batch = stale[start:start + PR_BATCH]
            decl, parts, variables = [], [], {}
            for i, (_, owner, name, number, _) in enumerate(batch):
                decl.append(f"$io{i}: String!, $in{i}: String!, $ip{i}: Int!")
                parts.append(f"i{i}: repository(owner: $io{i}, name: $in{i}) {{ issue(number: $ip{i}) {{ "
                             "comments(last: 1) { nodes { body createdAt author { login } url } } } }")
                variables.update({f"io{i}": owner, f"in{i}": name, f"ip{i}": number})
            data = self._graphql(f"query({', '.join(decl)}) {{ {' '.join(parts)} }}", variables)
            for i, (thread_id, _, _, _, updated_at) in enumerate(batch):
                nodes = (((data.get(f"i{i}") or {}).get("issue") or {}).get("comments") or {}).get("nodes") or []
                item = (nodes[-1] if nodes else None) or {}
                body = str(item.get("body") or "").strip()[:PREVIEW_BODY_CHARS]
                preview = {"kind": "conversation", "body": body, "created_at": item.get("createdAt"),
                           "author": ((item.get("author") or {}).get("login") or "Unknown"), "url": item.get("url") or ""}
                self.db.execute("UPDATE thread SET comment_preview=?, comment_preview_updated_at=? WHERE id=?",
                                (json.dumps(preview) if body else "", updated_at, thread_id))

    def _replace(self, table: str, rows: list[dict], *, poll_number: Optional[int] = None) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if table == "pr":
                if poll_number is not None:
                    if poll_number < self._f("pr_poll_written"):  # a poll that started later already landed
                        self.db.execute("COMMIT")
                        return
                    self.set_meta(pr_poll_written=poll_number)
                rows = self._apply_visibility(rows, poll_number)
            self.db.execute(f"DELETE FROM {table}")
            for r in rows:
                self.db.execute(f"INSERT OR REPLACE INTO {table}({', '.join(r)}) VALUES({', '.join('?' * len(r))})",
                                tuple(r.values()))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _apply_visibility(self, rows: list[dict], poll_number: Optional[int]) -> list[dict]:
        """End the hides this poll has news for, inside the caller's transaction. A poll that started before the
        hide, or got no answer for the pull request, says nothing about it: the hide and its row both stay, since
        without the row it could be neither polled nor unhidden."""
        by_key = {row["key"]: row for row in rows}
        for hide in self.db.execute("SELECT key, snapshot, after_poll FROM pr_visibility "
                                    "WHERE key NOT LIKE 'gitea:%'").fetchall():
            key = hide["key"]
            row = by_key.get(key)
            if not row or (poll_number is not None and hide["after_poll"] >= poll_number):
                kept = self.db.execute("SELECT * FROM pr WHERE key=?", (key,)).fetchone()
                if kept:
                    by_key[key] = dict(kept)
                continue
            try:
                baseline = json.loads(hide["snapshot"] or "{}")
                current = json.loads(row.get("unhide_snapshot") or "{}")
            except (ValueError, TypeError):
                baseline = current = {}
            signals = {field: row.get(field) for field in HIDE_SIGNALS}
            if row.get("state") in ("closed", "merged") or (
                    baseline and current and pr_unhide_reasons(baseline, {**current, **signals}, self.meta("login"))):
                self.db.execute("DELETE FROM pr_visibility WHERE key=?", (key,))
            else:  # follow these, so failing or being asked again after a recovery counts as news
                self.db.execute("UPDATE pr_visibility SET snapshot=? WHERE key=?", (json.dumps({**baseline, **signals}), key))
        return list(by_key.values())

    def _replace_source(self, source: str, rows: list[dict]) -> None:
        """Atomically replace just one provider's rows without touching the other inbox."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            previous = {r["id"]: dict(r) for r in self.db.execute("SELECT id, type, unread, updated_at, last_read_at, comment_preview, comment_preview_updated_at FROM thread WHERE source=?", (source,))}
            self.db.execute("DELETE FROM thread WHERE source=?", (source,))
            if source == "Gitea":
                # Gitea has no Done: an item marked Done here is left out until it changes there, and its
                # record goes once Gitea no longer lists the item.
                gone = {r["id"]: r["updated_at"] for r in self.db.execute("SELECT id, updated_at FROM dismissed")}
                listed = {row.get("id") for row in rows}
                for stale in [i for i in gone if i not in listed]:
                    self.db.execute("DELETE FROM dismissed WHERE id=?", (stale,))
                rows = [row for row in rows if row.get("id") not in gone or gone[row["id"]] != row.get("updated_at")]
            for row in rows:
                old = previous.get(row.get("id"))
                if old and old.get("updated_at") == row.get("updated_at"):
                    row = {**row, "comment_preview": old.get("comment_preview") or "",
                           "comment_preview_updated_at": old.get("comment_preview_updated_at")}
                if old and row.get("type") == "WorkflowRun" and old.get("unread") == 0 and old.get("updated_at") == row.get("updated_at"):
                    row = {**row, "unread": 0, "last_read_at": old.get("last_read_at")}
                cols = ", ".join(row)
                marks = ", ".join("?" for _ in row)
                self.db.execute(f"INSERT OR REPLACE INTO thread({cols}) VALUES({marks})", tuple(row.values()))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _signature(self) -> tuple:
        return (tuple(tuple(r) for r in self.db.execute("SELECT id, unread, updated_at FROM thread ORDER BY id")),
                tuple(tuple(r) for r in self.db.execute("SELECT key, state, ci, review FROM pr ORDER BY key")),
                tuple(r[0] for r in self.db.execute("SELECT key FROM pr_visibility ORDER BY key")))

    # ------------------------------------------------------------------ reading

    def hidden_pr_keys(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT key FROM pr_visibility")}

    def set_pr_visibility(self, keys: list[str], hidden: bool) -> list[str]:
        changed = []
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for key in dict.fromkeys(keys):
                if not isinstance(key, str):
                    continue
                if key.startswith("gitea:"):
                    if self._set_gitea_visibility(key, hidden):
                        changed.append(key)
                    continue
                row = self.db.execute("SELECT unhide_snapshot, updated_at, ci, review, review_requested FROM pr WHERE key=?", (key,)).fetchone()
                if not row:
                    continue
                if hidden:
                    try:
                        snapshot = json.loads(row["unhide_snapshot"] or "{}")
                        if not isinstance(snapshot, dict):
                            snapshot = {}
                    except (ValueError, TypeError):
                        snapshot = {}
                    snapshot.update({field: row[field] for field in ("updated_at", *HIDE_SIGNALS)})
                    count = self.db.execute("INSERT OR IGNORE INTO pr_visibility(key, snapshot, after_poll) VALUES(?, ?, ?)",
                                            (key, json.dumps(snapshot), int(self._f("pr_poll_started")))).rowcount
                else:
                    count = self.db.execute("DELETE FROM pr_visibility WHERE key=?", (key,)).rowcount
                if count:
                    changed.append(key)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return changed

    def _set_gitea_visibility(self, key: str, hidden: bool) -> bool:
        """Hide or show one Gitea pull request, inside the caller's transaction. Nothing is asked of Gitea here:
        the time of the hide and the newest mirrored run are what later checks are compared with."""
        if not hidden:
            return self.db.execute("DELETE FROM pr_visibility WHERE key=?", (key,)).rowcount > 0
        rows = [dict(r) for r in self.db.execute(
            "SELECT source, type, api_url, reason FROM thread WHERE source='Gitea' ORDER BY updated_at DESC")]
        rows = [r for r in rows if gitea_pr_key(r) == key]
        if not rows:
            return False
        run = next((r["reason"] for r in rows if r["type"] == "WorkflowRun"), "")
        snapshot = {"id": secrets.token_hex(8), "updated_at": self.clock(),
                    "ci": "failure" if run in ("failure", "timed_out") else run}
        return self.db.execute("INSERT OR IGNORE INTO pr_visibility(key, snapshot) VALUES(?, ?)",
                               (key, json.dumps(snapshot))).rowcount > 0

    def prs(self) -> dict[str, dict]:
        hidden = self.hidden_pr_keys()
        return {r["key"]: {**dict(r), "hidden": r["key"] in hidden} for r in self.db.execute("SELECT * FROM pr")}

    def pr_row(self, repo: str, number: int) -> Optional[dict]:
        """One mirrored pull request by repository and number, or ``None`` when the mirror does not know it."""
        r = self.db.execute("SELECT * FROM pr WHERE key=?", (f"{repo}#{number}",)).fetchone()
        return dict(r) if r and not is_ignored_repo(self.conf, repo) else None

    def own_repo(self, row: dict) -> bool:
        """Whether a mirrored pull request is in one of your repositories: the owner search found it
        (``in_my_repos``, which leaves out the ones you opened) or the repository is under the signed-in login.
        Never decided by who opened it. Unknown is "not yours"."""
        login = (self.meta("login") or "").lower()
        return bool(row.get("in_my_repos")) or bool(login) and str(row.get("repo") or "").split("/", 1)[0].lower() == login

    def live_pr(self, repo: str, number: int) -> tuple[str, str]:
        """The pull request's state on GitHub right now (``open`` or ``closed``; a merged one is ``closed``, ``""``
        when GitHub did not say) and its current head commit (``""`` when not a full commit id). One read."""
        _, _, out = self._call("GET", f"/repos/{repo}/pulls/{int(number)}")
        out = out if isinstance(out, dict) else {}
        state = str(out.get("state") or "").lower()
        head = str((out.get("head") or {}).get("sha") or "").lower() if isinstance(out.get("head"), dict) else ""
        return (state if state in ("open", "closed") else ""), (head if HEAD_RE.match(head) else "")

    def live_pr_state(self, repo: str, number: int) -> str:
        """The state half of ``live_pr``. Callers treat anything but ``open`` as not open."""
        return self.live_pr(repo, number)[0]

    # ------------------------------------------------------------------ merging

    def merge_gate(self, repo: str, number: int) -> dict:
        """Read the pull request live (never the mirror) and say whether it may be merged: not a draft, exact head
        green (the rollup belongs to that head), GitHub's own merge state CLEAN (required checks and branch
        protection satisfied, up to date), approved, and no unresolved review thread. Strict on purpose: anything
        it cannot verify is a failed gate. Read only."""
        owner, name = repo.split("/", 1)
        data = self._graphql(MERGE_QUERY, {"o": owner, "n": name, "p": int(number)})
        pr = ((data.get("repository") or {}).get("pullRequest")) or None
        if not pr:
            return {"ok": False, "head": "", "title": "", "gates": [_gate("found", "Pull request found", False,
                                                                           "GitHub does not return it.")]}
        head = str(pr.get("headRefOid") or "")
        commit = ((((pr.get("commits") or {}).get("nodes")) or [{}])[-1] or {}).get("commit") or {}
        rollup = (commit.get("statusCheckRollup") or {}).get("state") or ""
        threads = pr.get("reviewThreads") or {}
        counted = isinstance(threads.get("totalCount"), int)  # not answered is not "none"
        total = threads["totalCount"] if counted else 0
        unresolved = sum(1 for t in (threads.get("nodes") or []) if not (t or {}).get("isResolved"))
        decision, state = str(pr.get("reviewDecision") or ""), str(pr.get("mergeStateStatus") or "")
        author = str(((pr.get("author") or {}).get("login")) or "").lower()
        fresh = any(r and r.get("state") == "APPROVED" and ((r.get("commit") or {}).get("oid") == head)
                    and str((r.get("author") or {}).get("login") or "").lower() not in ("", author)
                    for r in ((pr.get("latestOpinionatedReviews") or {}).get("nodes") or []))
        gates = [
            _gate("open", "Open and ready", pr.get("state") == "OPEN" and not pr.get("isDraft"),
                  "Draft pull requests are not merged." if pr.get("isDraft") else f"State {pr.get('state')}."),
            _gate("ci", "CI green on this exact head", rollup == "SUCCESS" and commit.get("oid") == head,
                  f"CI on {head[:8]} is {rollup.lower() or 'not reported'}."),
            _gate("approval", "Approved", decision == "APPROVED",
                  {"CHANGES_REQUESTED": "Changes are requested.", "REVIEW_REQUIRED": "A required review is missing.",
                   "": "No approving review is recorded."}.get(decision, f"Review decision {decision}.")),
            _gate("fresh", "Approved on this exact head by someone other than the author", fresh,
                  "No approval from another account is recorded on this head (an older head's approval does not count)."),
            _gate("threads", "No unresolved review findings", counted and total <= 100 and unresolved == 0,
                  "GitHub did not say; not verified." if not counted else
                  f"{unresolved} unresolved thread(s)." if total <= 100 else "More than 100 threads; not verified."),
            _gate("protection", "Branch protection satisfied", state == "CLEAN" and pr.get("mergeable") == "MERGEABLE",
                  f"GitHub reports {state.lower() or 'unknown'} / {str(pr.get('mergeable') or 'unknown').lower()}."),
        ]
        return {"ok": all(g["ok"] for g in gates) and bool(HEAD_RE.match(head)), "head": head,
                "title": str(pr.get("title") or "")[:300], "base": str(pr.get("baseRefName") or ""), "gates": gates}

    def merge(self, repo: str, number: int, head: str, method: str) -> dict:
        """Merge through GitHub's normal merge endpoint, pinned to ``head`` so a push after the check makes GitHub
        refuse it. Branch protection applies as it does for anyone; nothing here bypasses it. The caller has
        already confirmed and re-run ``merge_gate``."""
        _, _, out = self._call("PUT", f"/repos/{repo}/pulls/{int(number)}/merge",
                               body={"sha": head, "merge_method": method})
        if not (isinstance(out, dict) and out.get("merged")):
            return {"ok": False, "message": str((out or {}).get("message") or "GitHub did not merge it.")[:300]}
        self.db.execute("UPDATE pr SET state='merged' WHERE key=?", (f"{repo}#{int(number)}",))
        return {"ok": True, "message": "Merged."}

    def comment_details(self, repo: str, number: int, thread_id: Optional[str] = None) -> list[dict]:
        """Read comments only for a PR known to this mirror or a known notification's exact PR subject."""
        if not REPO_RE.fullmatch(repo or "") or not isinstance(number, int) or not 1 <= number <= 10_000_000:
            raise GitHubError("Unknown pull request.")
        known = self.pr_row(repo, number) is not None
        issue_only = False
        if thread_id:
            row = self.db.execute("SELECT * FROM thread WHERE id=? AND source='GitHub'", (thread_id,)).fetchone()
            url = (row["api_url"] or "") if row else ""
            match = PR_API_RE.fullmatch(url)
            issue_match = ISSUE_API_RE.fullmatch(url)
            selected = match or issue_match
            known = bool(selected and f"{selected.group(1)}/{selected.group(2)}" == repo and int(selected.group(3)) == number)
            issue_only = bool(known and issue_match and not match)
        if not known:
            raise GitHubError("Unknown pull request or issue.")
        endpoints = [(f"/repos/{repo}/issues/{number}/comments", "conversation")]
        if not issue_only:
            endpoints.extend([(f"/repos/{repo}/pulls/{number}/reviews", "review"),
                              (f"/repos/{repo}/pulls/{number}/comments", "inline")])
        out = []
        for endpoint, kind in endpoints:
            _, headers, first = self._call("GET", f"{endpoint}?per_page=100&page=1")
            # GitHub orders these collections oldest first. Start at the last page and step back only while
            # this kind has fewer non-empty comments than the panel shows (a last page can be short or hold
            # only empty review summaries).
            links = next((value for key, value in (headers or {}).items() if str(key).lower() == "link"), "")
            last = re.search(r"<[^>]*[?&]page=(\d+)[^>]*>;\s*rel=\"last\"", str(links))
            page, found = max(1, int(last.group(1))) if last else 1, 0
            while page >= 1 and found < DETAIL_COMMENT_LIMIT:
                rows = first if page == 1 else self._call("GET", f"{endpoint}?per_page=100&page={page}")[2]
                for item in rows if isinstance(rows, list) else []:
                    body = str(item.get("body") or "")
                    if not body.strip():
                        continue
                    found += 1
                    out.append({"kind": kind, "body": body, "created_at": item.get("created_at") or item.get("submitted_at"),
                                "author": ((item.get("user") or {}).get("login") or "Unknown"), "url": item.get("html_url") or "",
                                "path": item.get("path") or ""})
                page -= 1
        out.sort(key=lambda c: _ts(c.get("created_at")) or 0, reverse=True)
        return out[:DETAIL_COMMENT_LIMIT]

    def threads(self, view: str = "unread", category: str = "all") -> list[dict]:
        """Inbox threads, newest first, each with its categories and (for a pull request) its state and CI."""
        prs = self.prs()
        hidden = self.hidden_pr_keys()
        where = "unread=1" if view == "unread" else "1"
        out = []
        for r in self.db.execute(f"SELECT * FROM thread WHERE {where} ORDER BY updated_at DESC"):
            d = dict(r)
            if is_ignored_repo(self.conf, d["repo"]):
                continue
            d["unread"], d["private"] = bool(d["unread"]), bool(d["private"])
            d["pr_key"] = pr_key_of(d["api_url"])
            d["comment_key"] = comment_key_of(d["api_url"])
            pr = prs.get(d["pr_key"]) or {}
            d["pr"] = {k: pr.get(k) for k in ("state", "ci", "review", "draft", "number", "repo", "author")} if pr else None
            if d["pr"]:
                d["pr"]["draft"] = bool(pr.get("draft"))
                d["pr"]["hidden"] = bool(pr.get("hidden"))
                d["pr"]["mine"] = bool(pr.get("mine"))
                d["pr"]["in_my_repos"] = bool(pr.get("in_my_repos"))
                d["pr"]["own_repo"] = self.own_repo(pr)
            key = gitea_pr_key(d)
            if key:  # only what hiding needs: the mirror holds no state or CI for a Gitea pull request
                d["pr"] = {"key": key, "repo": d["repo"], "number": int(key.rpartition("#")[2]), "hidden": key in hidden}
            d["categories"] = categories(d, prs)
            cached = (prs.get(d["pr_key"] or "") or {}) if d["source"] == "GitHub" else {}
            d["comment_preview"] = ([json.loads(d["comment_preview"])] if d.get("comment_preview") else
                                     json.loads(cached.get("comments") or "[]")[:1])
            if category == "all" or category in d["categories"]:
                out.append(d)
        return out

    def pull_requests(self) -> dict:
        """Open pull requests that are waiting: ``maintainer`` (yours in other people's repositories, not a draft,
        no approval or changes requested yet), ``my_repos`` (opened by others in yours) and ``review`` (your
        review requested elsewhere)."""
        login = (self.meta("login") or "").lower()
        rows = [dict(r) for r in self.db.execute("SELECT * FROM pr WHERE state='open' ORDER BY updated_at DESC")
                if not is_ignored_repo(self.conf, r["repo"])]
        hidden = self.hidden_pr_keys()
        for r in rows:
            r["draft"] = bool(r["draft"])
            r["hidden"] = r["key"] in hidden
            r["own_repo"] = self.own_repo(r)
        theirs = lambda r: r["repo"].split("/", 1)[0].lower() != login
        return {"maintainer": [r for r in rows if r["mine"] and theirs(r) and not r["draft"] and r["review"] not in SETTLED],
                "my_repos": [r for r in rows if r["in_my_repos"]],
                "review": [r for r in rows if r["review_requested"] and not r["in_my_repos"]]}

    def counts(self) -> dict:
        prs = self.prs()
        hidden = self.hidden_pr_keys()
        per = {c: 0 for c in CATEGORIES}
        total = 0
        for r in self.db.execute("SELECT * FROM thread"):
            d = dict(r)
            if is_ignored_repo(self.conf, d["repo"]) or thread_pr_key(d) in hidden:
                continue
            total += 1
            if d["unread"]:
                d["pr_key"] = pr_key_of(d["api_url"])
                for c in categories(d, prs):
                    per[c] += 1
        per["waiting"] = sum(1 for group in self.pull_requests().values() for pr in group if not pr["hidden"])
        return {"unread": per["all"], "total": total, "category_unread": per}

    def cleanup_read_threads(self, now: Optional[float] = None) -> int:
        """Clear already-read threads from the local mirror that exceed ``read_cleanup_max_age_days`` or
        ``read_cleanup_max_items``. Unread threads are never modified or deleted, and no GitHub API call is made."""
        max_age_days, max_items = read_cleanup_config(self.conf)
        if not max_age_days and not max_items:
            return 0
        now_ts = self.clock() if now is None else float(now)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            rows = [dict(r) for r in self.db.execute(
                "SELECT id, repo, updated_at, last_read_at FROM thread WHERE unread=0")
                if not is_ignored_repo(self.conf, r["repo"])]
            to_remove: set[str] = set()
            if max_age_days:
                cutoff = now_ts - max_age_days * 86400
                for r in rows:
                    ts = _read_timestamp(r)
                    if ts is not None and ts < cutoff:
                        to_remove.add(r["id"])
            if max_items and len(rows) > max_items:
                ordered = sorted(rows, key=lambda r: (
                    1 if _read_timestamp(r) is not None else 0,
                    _read_timestamp(r) or 0.0,
                    _thread_sort_id(r["id"]),
                ), reverse=True)
                for r in ordered[max_items:]:
                    to_remove.add(r["id"])
            removed = 0
            for tid in sorted(to_remove):
                removed += self.db.execute("DELETE FROM thread WHERE id=? AND unread=0", (tid,)).rowcount
            self.db.execute("COMMIT")
            return removed
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    # ------------------------------------------------------------------ acting

    def act(self, thread: str, action: str) -> dict:
        """``read`` (mark read), ``done`` (out of the inbox) or ``mute`` (unsubscribe, then done)."""
        gitea_id = re.fullmatch(r"gitea:(n|r):(\d{1,20})", str(thread))
        if gitea_id:
            row = self.db.execute("SELECT repo, source FROM thread WHERE id=?", (str(thread),)).fetchone()
            if not row or row["source"] != "Gitea":
                return {"ok": False, "message": "That Gitea item is no longer in the inbox."}
            if is_ignored_repo(self.conf, row["repo"]):
                return {"ok": False, "message": "This repository is ignored in Advanced GitHub settings."}
            if action not in ("read", "done"):
                return {"ok": False, "message": "Only Mark read and Done are available for Gitea items."}
            if gitea_id.group(1) == "n":
                try:
                    gitea.mark_read(str(self.conf.get("gitea_api_url") or ""), gitea_id.group(2), self.gitea_token)
                except gitea.GiteaError as exc:
                    raise GitHubError(str(exc)) from exc
                message = "Marked read on Gitea."
            else:
                message = "Marked read in this inbox."
            now = self.clock()
            if action == "done":
                # Gitea has no Done of its own: read there, and kept out of this inbox until it changes.
                kept = self.db.execute("SELECT updated_at FROM thread WHERE id=?", (str(thread),)).fetchone()
                self.db.execute("INSERT OR REPLACE INTO dismissed VALUES(?, ?)", (str(thread), kept["updated_at"] if kept else None))
                self.db.execute("DELETE FROM thread WHERE id=?", (str(thread),))
                return {"ok": True, "message": "Marked done in this inbox" + (" and read on Gitea." if gitea_id.group(1) == "n" else ".")}
            self.db.execute("UPDATE thread SET unread=0, last_read_at=? WHERE id=?", (now, str(thread)))
            return {"ok": True, "message": message}
        if not THREAD_RE.match(str(thread)):
            return {"ok": False, "message": "Not a GitHub thread id."}
        row = self.db.execute("SELECT repo FROM thread WHERE id=?", (str(thread),)).fetchone()
        if row and is_ignored_repo(self.conf, row["repo"]):
            return {"ok": False, "message": "This repository is ignored in Advanced GitHub settings."}
        if action == "read":
            self._call("PATCH", f"/notifications/threads/{thread}")
            now = self.clock()
            self.db.execute("UPDATE thread SET unread=0, last_read_at=? WHERE id=?", (now, thread))
            self.cleanup_read_threads(now)
            return {"ok": True, "message": "Marked read on GitHub."}
        if action in ("done", "mute"):
            if action == "mute":
                self._call("PUT", f"/notifications/threads/{thread}/subscription", body={"ignored": True})
            self._call("DELETE", f"/notifications/threads/{thread}")
            self.db.execute("DELETE FROM thread WHERE id=?", (thread,))
            return {"ok": True, "message": "Unsubscribed and marked done." if action == "mute" else "Marked done."}
        return {"ok": False, "message": f"Unknown action {action!r}."}

    def read_all(self, repo: Optional[str] = None) -> dict:
        """Mark every notification read, or one repository's (``owner/name``)."""
        now = self.clock()
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        if repo:
            if not REPO_RE.match(repo):
                return {"ok": False, "message": "Not a repository name."}
            if is_ignored_repo(self.conf, repo):
                return {"ok": False, "message": "This repository is ignored in Advanced GitHub settings."}
            targets = [repo]
        else:
            targets, page = set(), 1
            while True:
                _, headers, notifications = self._call(
                    "GET", f"/notifications?all=false&per_page={PAGE}&page={page}")
                for notification in notifications if isinstance(notifications, list) else []:
                    repo_name = ((notification.get("repository") or {}).get("full_name") or "")
                    if REPO_RE.match(repo_name) and not is_ignored_repo(self.conf, repo_name):
                        targets.add(repo_name)
                if 'rel="next"' not in (headers.get("link") or ""):
                    break
                page += 1
            targets = sorted(targets)
        n, completed, failed = 0, 0, []
        for target in targets:
            try:
                self._call("PUT", f"/repos/{target}/notifications", body={"last_read_at": stamp})
            except GitHubError as exc:
                failed.append(f"{target}: {exc}")
                continue
            completed += 1
            n += self.db.execute("UPDATE thread SET unread=0, last_read_at=? WHERE repo=? AND source='GitHub' AND unread=1", (now, target)).rowcount
        g = None if repo else self._read_all_gitea(now, failed)
        if completed or g:
            self.cleanup_read_threads(now)
        also = "" if g is None else f" and {g} on Gitea"
        if failed:
            return {"ok": False, "message": f"Marked notifications read in {completed} repositories{also}; "
                    f"failed in {len(failed)}: {'; '.join(failed)}"}
        return {"ok": True, "message": f"Marked {n} read on GitHub{also}."}

    def _read_all_gitea(self, now: float, failed: list) -> Optional[int]:
        """Mark every unread Gitea item read: a notification on Gitea, thread by thread, so an ignored
        repository keeps its state; an Actions run in this inbox only. ``None`` when Gitea is not set up."""
        api_url = str(self.conf.get("gitea_api_url") or "").strip()
        if not (api_url and str(self.conf.get("gitea_web_url") or "").strip() and self.gitea_token):
            return None
        done = 0
        rows = [dict(r) for r in self.db.execute("SELECT id, repo FROM thread WHERE source='Gitea' AND unread=1")]
        for row in rows:
            if is_ignored_repo(self.conf, row["repo"]):
                continue
            kind, _, ident = row["id"].removeprefix("gitea:").partition(":")
            if kind == "n":
                try:
                    gitea.mark_read(api_url, ident, self.gitea_token)
                except gitea.GiteaError as exc:
                    failed.append(f"Gitea {row['repo']}: {exc}")
                    continue
            done += self.db.execute("UPDATE thread SET unread=0, last_read_at=? WHERE id=?", (now, row["id"])).rowcount
        return done
