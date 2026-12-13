"""advanced-github core: a local mirror of the owner's GitHub notification inbox and open pull requests.

GitHub has no webhook for notifications, so this polls the Notifications API the way GitHub asks clients to:
conditional requests (``If-Modified-Since``; a 304 costs no rate limit) no more often than ``X-Poll-Interval``.
A full answer replaces the mirror, so it shows what GitHub's inbox shows (Done threads drop out).

Pull requests (the ones in the inbox, the owner's own open ones and those waiting on the owner's review) get
their state, CI rollup and review decision from one batched GraphQL query every ``PR_EVERY`` seconds.

One mirror per profile, under that profile's home (``plugin-data/advanced-github``); ``shared_mirror: true``
opts a profile into one mirror under the root home instead. Stdlib only; the token comes from the profile's
``GH_TOKEN`` or ``GITHUB_TOKEN``, else ``gh auth token``, and is never written anywhere.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from email.utils import formatdate
from pathlib import Path
from typing import Any, Callable, Optional

PLUGIN = "advanced-github"
API = "https://api.github.com"
MIN_POLL = 60          # GitHub's usual X-Poll-Interval; never poll faster
FULL_EVERY = 600       # an unconditional refresh this often catches reads and Dones made elsewhere
PR_EVERY = 120         # pull request state and CI refresh
PAGE = 50
PR_BATCH = 40          # pull requests per GraphQL query
TOKEN_TTL = 600
SCHEMA_VERSION = "3"
THREAD_RE = re.compile(r"^\d{1,20}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PR_API_RE = re.compile(r"^https://api\.github\.com/repos/([^/]+)/([^/]+)/pulls/(\d+)$")
DEFAULTS = {"poll_seconds": 60, "max_threads": 100, "token_command": "gh auth token", "shared_mirror": False}
# The page's categories, in order. A thread can be in several; "all" is everything. "waiting" lists open
# pull requests rather than notifications: yours waiting on a maintainer's review, and others' in your repos.
CATEGORIES = {"all": "All", "comments": "Comments", "issues": "Issues", "red": "PRs CI failing",
              "green": "PRs CI green", "waiting": "PRs waiting"}
SETTLED = ("approved", "changes_requested")  # a review decision that means nobody is waiting on a maintainer
CI = {"SUCCESS": "success", "FAILURE": "failure", "ERROR": "failure", "PENDING": "pending", "EXPECTED": "pending"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS thread(
  id TEXT PRIMARY KEY, repo TEXT NOT NULL, type TEXT, title TEXT, reason TEXT, unread INTEGER NOT NULL,
  updated_at REAL, last_read_at REAL, url TEXT, api_url TEXT, comment_url TEXT,
  private INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS pr(
  key TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, title TEXT, url TEXT, author TEXT,
  state TEXT, draft INTEGER NOT NULL DEFAULT 0, ci TEXT, review TEXT, updated_at REAL,
  mine INTEGER NOT NULL DEFAULT 0, review_requested INTEGER NOT NULL DEFAULT 0, in_inbox INTEGER NOT NULL DEFAULT 0,
  in_my_repos INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""

PR_FIELDS = """fragment P on PullRequest { number title url state isDraft reviewDecision updatedAt
  author { login } repository { nameWithOwner }
  commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } }"""

Fetch = Callable[[str, str, dict, Optional[bytes]], tuple[int, dict, bytes]]


class GitHubError(Exception):
    pass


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


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return min(max(int(value), low), high)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- GitHub

_token: dict[str, Any] = {"value": None, "at": 0.0, "command": None}


def env_token() -> str:
    """``GH_TOKEN`` or ``GITHUB_TOKEN`` from the active profile's environment, via Hermes' own lookup."""
    try:
        from hermes_cli.config import get_env_value
    except Exception:
        return ""
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = (get_env_value(name) or "").strip()
        if value:
            return value
    return ""


def token(command: str = DEFAULTS["token_command"], now: Optional[float] = None, env: Optional[str] = None) -> str:
    """The profile's ``GH_TOKEN`` / ``GITHUB_TOKEN``, else the output of ``token_command`` (cached ten minutes)."""
    env = env_token() if env is None else env
    if env:
        return env
    now = time.time() if now is None else now
    if _token["value"] and _token["command"] == command and now - _token["at"] < TOKEN_TTL:
        return _token["value"]
    try:
        run = subprocess.run(str(command).split(), capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitHubError(f"no GitHub token: {command!r} failed ({exc}). Run `gh auth login` as the gateway user.")
    value = (run.stdout or "").strip().splitlines()[0:1]
    if run.returncode != 0 or not value:
        raise GitHubError("no GitHub token: run `gh auth login` as the gateway user, or set GH_TOKEN.")
    _token.update(value=value[0].strip(), at=now, command=command)
    return _token["value"]


def http_fetch(method: str, url: str, headers: dict, body: Optional[bytes] = None) -> tuple[int, dict, bytes]:
    """One HTTPS request. Returns (status, lower-cased headers, body); 304 and 4xx/5xx are not exceptions."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            return res.status, {k.lower(): v for k, v in res.headers.items()}, res.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read() or b""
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
            "private": 1 if repo.get("private") else 0}


def pr_row(node: dict) -> Optional[dict]:
    if not isinstance(node, dict) or not node.get("number") or not node.get("repository"):
        return None
    commits = ((node.get("commits") or {}).get("nodes") or [{}])
    rollup = (((commits[-1] or {}).get("commit") or {}).get("statusCheckRollup") or {}).get("state")
    repo = node["repository"]["nameWithOwner"]
    return {"key": f"{repo}#{node['number']}", "repo": repo, "number": int(node["number"]),
            "title": (node.get("title") or "")[:300], "url": node.get("url") or "",
            "author": (node.get("author") or {}).get("login") or "", "state": (node.get("state") or "").lower(),
            "draft": 1 if node.get("isDraft") else 0, "ci": CI.get(str(rollup or ""), ""),
            "review": (node.get("reviewDecision") or "").lower(), "updated_at": _ts(node.get("updatedAt"))}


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
    if t.get("comment_url") or t["reason"] in ("comment", "mention", "team_mention"):
        out.append("comments")
    return out


def pr_key_of(api_url: str) -> str:
    m = PR_API_RE.match(api_url or "")
    return f"{m.group(1)}/{m.group(2)}#{m.group(3)}" if m else ""


# --------------------------------------------------------------------------- the mirror

class Mirror:
    """The local copy of the inbox and pull requests, plus the calls that change them on GitHub."""

    def __init__(self, path: Optional[Path] = None, fetch: Fetch = http_fetch,
                 clock: Callable[[], float] = time.time, conf: Optional[dict] = None):
        self.conf = conf if conf is not None else settings()
        self.path = Path(path or data_dir(self.conf)) / "github.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fetch, self.clock = fetch, clock
        self.env_token = env_token()  # read here, in the profile's scope, not in a worker thread
        self.db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);")
        if self.meta("schema") != SCHEMA_VERSION:  # a cache: rebuild it rather than migrate it
            self.db.executescript("DROP TABLE IF EXISTS thread; DROP TABLE IF EXISTS pr; DELETE FROM meta;")
        self.db.executescript(SCHEMA)
        self.set_meta(schema=SCHEMA_VERSION)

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

    def status(self) -> dict:
        return {"last_poll": self._f("last_poll") or None, "last_ok": self._f("last_ok") or None,
                "error": self.meta("error") or None, "login": self.meta("login") or None,
                "interval": int(self._f("interval") or MIN_POLL), "prs_at": self._f("prs_at") or None}

    # ------------------------------------------------------------------ requests

    def _call(self, method: str, path: str, *, headers: Optional[dict] = None,
              body: Optional[dict] = None) -> tuple[int, dict, Any]:
        h = {"Authorization": f"Bearer {token(self.conf.get('token_command') or DEFAULTS['token_command'], env=self.env_token)}",
             "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
             "User-Agent": "hermes-advanced-github"}
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h["Content-Type"] = "application/json"
        status, rh, raw = self.fetch(method, API + path, h, data)
        if status == 401:
            _token.update(value=None, at=0.0)
            raise GitHubError("GitHub refused the token (401). Run `gh auth login` again as the gateway user.")
        if status == 403 and rh.get("x-ratelimit-remaining") == "0":
            raise GitHubError("GitHub rate limit reached; the next poll waits for the reset.")
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        if status >= 400:
            msg = (parsed or {}).get("message") if isinstance(parsed, dict) else ""
            raise GitHubError(f"GitHub {method} {path.split('?')[0]}: {status} {msg or ''}".strip())
        return status, rh, parsed

    def _graphql(self, query: str, variables: dict) -> dict:
        _, _, out = self._call("POST", "/graphql", body={"query": query, "variables": variables})
        if not isinstance(out, dict) or (out.get("errors") and not out.get("data")):
            msg = "; ".join(str(e.get("message")) for e in (out or {}).get("errors") or [])[:300]
            raise GitHubError(f"GitHub GraphQL: {msg or 'no data'}")
        return out.get("data") or {}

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
            if inbox == "changed" or force or now - self._f("prs_at") >= PR_EVERY:
                self._poll_prs(now)
        except GitHubError as exc:
            self.set_meta(error=str(exc))
            raise
        self.set_meta(error="", last_ok=now)
        return "changed" if self._signature() != before else "unchanged"

    def _poll_inbox(self, now: float, force: bool) -> str:
        if not self.meta("login"):
            _, _, me = self._call("GET", "/user")
            self.set_meta(login=(me or {}).get("login") or "")
        headers = {}
        conditional = bool(not force and self.meta("modified") and now - self._f("last_full") < FULL_EVERY)
        if conditional:
            headers["If-Modified-Since"] = self.meta("modified")
        cap = _int(self.conf.get("max_threads"), 100, PAGE, 1000)
        rows, modified, page = [], "", 1
        while len(rows) < cap:
            status, rh, data = self._call("GET", f"/notifications?all=true&per_page={PAGE}&page={page}",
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
        self._replace("thread", rows[:cap])
        self.set_meta(modified=modified, last_full=self._f("last_full") if conditional else now)
        return "changed"

    def _poll_prs(self, now: float) -> None:
        """State, CI and review for the inbox's pull requests and the owner's open ones, in batches."""
        wanted = []
        for r in self.db.execute("SELECT api_url FROM thread WHERE type='PullRequest'"):
            m = PR_API_RE.match(r["api_url"] or "")
            if m and (m.group(1), m.group(2), int(m.group(3))) not in wanted:
                wanted.append((m.group(1), m.group(2), int(m.group(3))))
        found: dict[str, dict] = {}
        login = self.meta("login")
        open_prs = "is:pr is:open archived:false"
        searches = {"mine": f"{open_prs} author:@me", "review": f"{open_prs} review-requested:@me"}
        if login:  # pull requests other people opened in the owner's own repositories
            searches["owned"] = f"{open_prs} user:{login} -author:@me"
        chunks = [wanted[i:i + PR_BATCH] for i in range(0, len(wanted), PR_BATCH)] or [[]]
        for n, chunk in enumerate(chunks):
            decl, parts, variables = [], [], {}
            if n == 0:
                for label, q in searches.items():
                    decl.append(f"$q_{label}: String!")
                    parts.append(f"{label}: search(query: $q_{label}, type: ISSUE, first: 50) {{ nodes {{ ...P }} }}")
                    variables[f"q_{label}"] = q
            for i, (owner, name, number) in enumerate(chunk):
                decl.append(f"$o{i}: String!, $n{i}: String!, $p{i}: Int!")
                parts.append(f"t{i}: repository(owner: $o{i}, name: $n{i}) {{ pullRequest(number: $p{i}) {{ ...P }} }}")
                variables.update({f"o{i}": owner, f"n{i}": name, f"p{i}": number})
            query = f"query{'(' + ', '.join(decl) + ')' if decl else ''} {{ {' '.join(parts)} }}\n{PR_FIELDS}"
            data = self._graphql(query, variables)
            for i in range(len(chunk)):
                row = pr_row(((data.get(f"t{i}") or {}).get("pullRequest")))
                if row:
                    row["in_inbox"] = 1
                    found[row["key"]] = {**found.get(row["key"], {}), **row}
            for label, flag in (("mine", "mine"), ("review", "review_requested"), ("owned", "in_my_repos")):
                for node in ((data.get(label) or {}).get("nodes") or []):
                    row = pr_row(node)
                    if row:
                        found[row["key"]] = {**found.get(row["key"], {}), **row, flag: 1}
        rows = [{"mine": 0, "review_requested": 0, "in_inbox": 0, "in_my_repos": 0, **r} for r in found.values()]
        self._replace("pr", rows)
        self.set_meta(prs_at=now)

    def _replace(self, table: str, rows: list[dict]) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(f"DELETE FROM {table}")
            for r in rows:
                self.db.execute(f"INSERT OR REPLACE INTO {table}({', '.join(r)}) VALUES({', '.join('?' * len(r))})",
                                tuple(r.values()))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _signature(self) -> tuple:
        return (tuple(tuple(r) for r in self.db.execute("SELECT id, unread, updated_at FROM thread ORDER BY id")),
                tuple(tuple(r) for r in self.db.execute("SELECT key, state, ci, review FROM pr ORDER BY key")))

    # ------------------------------------------------------------------ reading

    def prs(self) -> dict[str, dict]:
        return {r["key"]: dict(r) for r in self.db.execute("SELECT * FROM pr")}

    def threads(self, view: str = "unread", category: str = "all") -> list[dict]:
        """Inbox threads, newest first, each with its categories and (for a pull request) its state and CI."""
        prs = self.prs()
        where = "unread=1" if view == "unread" else "1"
        out = []
        for r in self.db.execute(f"SELECT * FROM thread WHERE {where} ORDER BY updated_at DESC"):
            d = dict(r)
            d["unread"], d["private"] = bool(d["unread"]), bool(d["private"])
            d["pr_key"] = pr_key_of(d["api_url"])
            pr = prs.get(d["pr_key"]) or {}
            d["pr"] = {k: pr.get(k) for k in ("state", "ci", "review", "draft", "number")} if pr else None
            d["categories"] = categories(d, prs)
            if category == "all" or category in d["categories"]:
                out.append(d)
        return out

    def pull_requests(self) -> dict:
        """Open pull requests that are waiting: ``maintainer`` (yours in other people's repositories, not a draft,
        no approval or changes requested yet), ``my_repos`` (opened by others in yours) and ``review`` (your
        review requested elsewhere)."""
        login = (self.meta("login") or "").lower()
        rows = [dict(r) for r in self.db.execute("SELECT * FROM pr WHERE state='open' ORDER BY updated_at DESC")]
        for r in rows:
            r["draft"] = bool(r["draft"])
        theirs = lambda r: r["repo"].split("/", 1)[0].lower() != login
        return {"maintainer": [r for r in rows if r["mine"] and theirs(r) and not r["draft"] and r["review"] not in SETTLED],
                "my_repos": [r for r in rows if r["in_my_repos"]],
                "review": [r for r in rows if r["review_requested"] and not r["in_my_repos"]]}

    def counts(self) -> dict:
        prs = self.prs()
        per = {c: 0 for c in CATEGORIES}
        total = 0
        for r in self.db.execute("SELECT * FROM thread"):
            d = dict(r)
            total += 1
            if d["unread"]:
                d["pr_key"] = pr_key_of(d["api_url"])
                for c in categories(d, prs):
                    per[c] += 1
        per["waiting"] = sum(len(v) for v in self.pull_requests().values())
        return {"unread": per["all"], "total": total, "category_unread": per}

    # ------------------------------------------------------------------ acting

    def act(self, thread: str, action: str) -> dict:
        """``read`` (mark read), ``done`` (out of the inbox) or ``mute`` (unsubscribe, then done)."""
        if not THREAD_RE.match(str(thread)):
            return {"ok": False, "message": "Not a GitHub thread id."}
        if action == "read":
            self._call("PATCH", f"/notifications/threads/{thread}")
            self.db.execute("UPDATE thread SET unread=0, last_read_at=? WHERE id=?", (self.clock(), thread))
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
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
        if repo:
            if not REPO_RE.match(repo):
                return {"ok": False, "message": "Not a repository name."}
            self._call("PUT", f"/repos/{repo}/notifications", body={"last_read_at": stamp})
            n = self.db.execute("UPDATE thread SET unread=0 WHERE repo=? AND unread=1", (repo,)).rowcount
        else:
            self._call("PUT", "/notifications", body={"last_read_at": stamp})
            n = self.db.execute("UPDATE thread SET unread=0 WHERE unread=1").rowcount
        return {"ok": True, "message": f"Marked {n} read on GitHub."}
