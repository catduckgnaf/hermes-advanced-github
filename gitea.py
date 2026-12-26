"""Optional self-hosted Gitea notification and Actions run adapter."""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Optional


MAX_RESPONSE_BYTES = 20 * 1024 * 1024
PAGE = 50
MAX_PAGES = 10
PULL_REF_RE = re.compile(r"@refs/pull/(\d{1,9})/")


class GiteaError(Exception):
    pass


def secret() -> str:
    try:
        from agent.secret_scope import get_secret
        return (get_secret("GITEA_TOKEN") or "").strip()
    except Exception:
        return ""


def _origin(url: str) -> tuple[str, str, Optional[int]]:
    p = urllib.parse.urlsplit(url)
    return p.scheme.lower(), (p.hostname or "").lower(), p.port


class _SameOrigin(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(req.full_url) != _origin(newurl):
            raise GiteaError("Gitea refused a cross-origin redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameOrigin())


def request(method: str, url: str, token: str) -> tuple[int, bytes]:
    req = urllib.request.Request(url, method=method, headers={"Authorization": f"token {token}",
        "Accept": "application/json", "User-Agent": "hermes-advanced-github"})
    try:
        with _OPENER.open(req, timeout=20) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise GiteaError("Gitea sent a response that is too large.")
            return response.status, raw
    except urllib.error.HTTPError as exc:
        raise GiteaError(f"Gitea request failed: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise GiteaError(f"Gitea unreachable: {exc}") from exc


def fetch(url: str, token: str) -> Any:
    _, raw = request("GET", url, token)
    try:
        return json.loads(raw) if raw else None
    except ValueError as exc:
        raise GiteaError("Gitea returned invalid JSON") from exc


def mark_read(api_base: str, notification_id: str, token: str) -> None:
    base = api_base.strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "https" or not parsed.netloc:
        raise GiteaError("Configure a valid HTTPS Gitea API URL.")
    if not notification_id.isdigit():
        raise GiteaError("Not a Gitea notification id.")
    request("PATCH", f"{base}/notifications/threads/{notification_id}", token)


def login(api_base: str, token: str, fetch_json: Callable[[str, str], Any] = None) -> str:
    """The account the token belongs to (``GET /user``), for the page to show. Empty when unknown."""
    base = api_base.strip().rstrip("/")
    if urllib.parse.urlsplit(base).scheme != "https" or not token:
        return ""
    me = (fetch_json or fetch)(f"{base}/user", token)
    return str((me or {}).get("login") or "")[:100] if isinstance(me, dict) else ""


def _time(value: Any) -> Optional[float]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _web_url(value: Any, web_base: str) -> str:
    """Keep only the API-provided path; never leak an internal API host into a link."""
    raw = str(value or "")
    parsed = urllib.parse.urlsplit(raw)
    path = parsed.path if parsed.scheme else raw
    if not path.startswith("/") or "\\" in path:
        return web_base
    base_path = urllib.parse.urlsplit(web_base).path.rstrip("/")
    if base_path and (path == base_path or path.startswith(base_path + "/")):
        path = path[len(base_path):]
    return web_base.rstrip("/") + path


def _notification(item: dict, web_base: str, api_base: str = "") -> dict:
    repo = item.get("repository") or {}
    subject = item.get("subject") or {}
    api_url = str(subject.get("url") or "")
    path = urllib.parse.urlsplit(api_url).path
    prefix = urllib.parse.urlsplit(api_base).path.rstrip("/") + "/repos/" if api_base else "/api/v1/repos/"
    url = _web_url(repo.get("html_url"), web_base)
    if path.startswith(prefix):
        parts = path[len(prefix):].split("/")
        if len(parts) >= 4:
            owner, name, kind, ident = parts[:4]
            if kind == "pulls":
                url = f"{web_base.rstrip('/')}/{owner}/{name}/pulls/{ident}"
            elif kind == "issues":
                url = f"{web_base.rstrip('/')}/{owner}/{name}/issues/{ident}"
            elif kind == "commits":
                url = f"{web_base.rstrip('/')}/{owner}/{name}/commit/{ident}"
    return {"id": f"gitea:n:{item.get('id')}", "repo": str(repo.get("full_name") or ""),
        "type": str(subject.get("type") or ""), "title": str(subject.get("title") or "")[:300],
        "reason": str(item.get("reason") or ""), "unread": 1 if item.get("unread") else 0,
        "updated_at": _time(item.get("updated_at")), "last_read_at": _time(item.get("last_read_at")),
        "url": url, "api_url": api_url, "comment_url": "", "private": 1 if repo.get("private") else 0,
        "source": "Gitea"}


def _run_pull(item: dict) -> Optional[int]:
    """The pull request an Actions run belongs to, when Gitea names one."""
    match = PULL_REF_RE.search(str(item.get("path") or ""))
    if match:
        return int(match.group(1))
    for pull in item.get("pull_requests") or []:  # a push to an open pull request's branch
        if isinstance(pull, dict) and isinstance(pull.get("number"), int):
            return pull["number"]
    return None


def _run(item: dict, web_base: str, api_base: str = "") -> Optional[dict]:
    conclusion = str(item.get("conclusion") or "").lower()
    if conclusion not in ("success", "failure", "cancelled", "timed_out", "action_required"):
        return None
    repo = item.get("repository") or {}
    name = str(repo.get("full_name") or "")
    if not name:
        return None
    url = _web_url(item.get("html_url"), web_base)
    number = _run_pull(item)
    api_url = f"{api_base}/repos/{name}/pulls/{number}" if number else ""
    return {"id": f"gitea:r:{item.get('id')}", "repo": name, "type": "WorkflowRun",
        "title": str(item.get("display_title") or "Actions run")[:300], "reason": conclusion,
        "unread": 1, "updated_at": _time(item.get("updated_at") or item.get("run_started_at")),
        "last_read_at": None, "url": url, "api_url": api_url, "comment_url": "",
        "private": 1 if repo.get("private") else 0, "source": "Gitea"}


def poll(api_base: str, web_base: str, token: str, fetch_json: Callable[[str, str], Any] = fetch) -> list[dict]:
    """Fetch one bounded inbox page and recent completed runs, returning normalized source rows."""
    api_base = api_base.strip().rstrip("/")
    web_base = web_base.strip().rstrip("/")
    try:
        parsed = urllib.parse.urlsplit(api_base)
        parsed.port  # Force validation; urlsplit defers invalid-port errors until accessed.
        web = urllib.parse.urlsplit(web_base)
    except ValueError as exc:
        raise GiteaError("Configure valid Gitea API and web URLs.") from exc
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise GiteaError("Configure a valid HTTPS Gitea API URL.")
    if web.scheme != "https" or not web.netloc or web.query or web.fragment:
        raise GiteaError("Configure a valid HTTPS Gitea web URL.")
    if not token:
        raise GiteaError("Set GITEA_TOKEN for this profile to enable Gitea.")
    notes = fetch_json(f"{api_base}/notifications?all=true&limit=100", token)
    runs = fetch_json(f"{api_base}/user/actions/runs?limit=100", token)
    if not isinstance(notes, list):
        raise GiteaError("Gitea returned an unexpected notifications response.")
    if not isinstance(runs, dict) or not isinstance(runs.get("workflow_runs"), list):
        raise GiteaError("Gitea returned an unexpected Actions runs response.")
    if any(not isinstance(item, dict) for item in notes):
        raise GiteaError("Gitea returned an unexpected notification item.")
    if any(not isinstance(item, dict) for item in runs["workflow_runs"]):
        raise GiteaError("Gitea returned an unexpected Actions run item.")
    rows = [_notification(n, web_base, api_base) for n in notes]
    rows.extend(r for item in runs["workflow_runs"] if (r := _run(item, web_base, api_base)))
    return rows


# --------------------------------------------------------------------------- hidden pull requests

def _objects(value: Any) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise GiteaError("Gitea returned an unexpected pull request answer.")
    return value


def _pages(url: str, token: str, fetch_json: Callable[[str, str], Any], field: str = "") -> list[dict]:
    """Every page of a list, up to ``MAX_PAGES``. The server may cap a page below what was asked, so only an empty
    page ends it; a list that does not end is a partial answer."""
    out: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        data = fetch_json(f"{url}?limit={PAGE}&page={page}", token)
        if field:
            if not isinstance(data, dict):
                raise GiteaError("Gitea returned an unexpected pull request answer.")
            data = data.get(field)
        batch = _objects(data)
        if not batch:
            return out
        out.extend(batch)
    raise GiteaError("Gitea returned more pages than are read.")


def _login_of(item: Any) -> str:
    return str(((item or {}).get("user") or {}).get("login") or "").casefold()


def _later(activity: dict, author: str, stamp: Any) -> None:
    when = _time(stamp)
    if author and when is not None and when > (_time(activity.get(author)) or 0):
        activity[author] = str(stamp)


def pull_signals(api_base: str, repo: str, number: int, token: str, login: str, since: float,
                 counts: Optional[dict] = None, fetch_json: Callable[[str, str], Any] = None) -> dict:
    """What a hidden pull request's attention rules compare: state, others' comments and reviews, the review
    decision, the user's review request and the head commit's status. Read only. Any failed, refused or
    unexpected answer raises ``GiteaError``, so a partial answer is never acted on.

    ``since`` is when it was hidden; ``counts`` the inline comment count per review already read, so a review's
    comments are read again only when that number changes (a reply joins an existing review)."""
    fetch_json = fetch_json or fetch
    base = api_base.strip().rstrip("/")
    root = f"{base}/repos/{urllib.parse.quote(repo, safe='/')}"
    pull = fetch_json(f"{root}/pulls/{int(number)}", token)
    if not isinstance(pull, dict) or pull.get("state") not in ("open", "closed"):
        raise GiteaError("Gitea returned an unexpected pull request answer.")
    if pull["state"] == "closed" or pull.get("merged"):
        return {"state": "closed"}
    sha = str((pull.get("head") or {}).get("sha") or "")
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise GiteaError("Gitea did not name the pull request's head commit.")
    me = login.casefold()
    activity: dict[str, str] = {}
    stamp = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Gitea's two comment lists (here and per review below) take no page or limit: one answer holds them all.
    # Reading them with _pages would get the same list on every page and never reach an empty one.
    comments = fetch_json(f"{root}/issues/{int(number)}/comments?since={urllib.parse.quote(stamp)}", token)
    for item in _objects(comments):
        _later(activity, _login_of(item), item.get("created_at"))
    reviews = sorted(_pages(f"{root}/pulls/{int(number)}/reviews", token, fetch_json),
                     key=lambda r: _time(r.get("submitted_at")) or 0)
    decisions: dict[str, str] = {}
    at_hide: dict[str, str] = {}  # the decision as it stood when the pull request was hidden
    requested_at = 0.0
    read: dict[str, int] = {}
    for review in reviews:
        author, state = _login_of(review), str(review.get("state") or "")
        if state == "REQUEST_REVIEW":  # a request made of this account, not something it did
            if author == me:
                requested_at = max(requested_at, _time(review.get("submitted_at")) or 0)
            continue
        if state == "PENDING":
            continue
        _later(activity, author, review.get("submitted_at"))
        if state in ("APPROVED", "REQUEST_CHANGES"):
            dismissed = bool(review.get("dismissed"))
            if not dismissed:
                decisions[author] = state
            if ((_time(review.get("submitted_at")) or 0) < since
                    and not (dismissed and (_time(review.get("updated_at")) or 0) < since)):
                at_hide[author] = state
        ident, total = str(review.get("id") or ""), int(review.get("comments_count") or 0)
        if ident.isdigit() and total:
            read[ident] = total
            if (counts or {}).get(ident) != total:
                url = f"{root}/pulls/{int(number)}/reviews/{ident}/comments"
                for item in _objects(fetch_json(url, token)):
                    _later(activity, _login_of(item), item.get("created_at"))
    statuses = _pages(f"{root}/commits/{sha}/status", token, fetch_json, field="statuses")
    failing = [s for s in statuses if s.get("status") in ("failure", "error")]
    ci = ("failure" if failing else "pending" if any(s.get("status") == "pending" for s in statuses)
          else "success" if statuses else "")
    def decision(by: dict) -> str:
        return "changes_requested" if "REQUEST_CHANGES" in by.values() else "approved" if by else ""

    return {
        "state": "open", "activity": activity, "ci": ci,
        # The oldest current failure: one from before the hide means it was already failing then.
        "ci_failed_at": min((_time(s.get("updated_at") or s.get("created_at")) or 0 for s in failing), default=0),
        "review": decision(decisions), "review_at_hide": decision(at_hide),
        "review_requested": any(str((u or {}).get("login") or "").casefold() == me
                                for u in _objects(pull.get("requested_reviewers"))),
        "requested_at": requested_at, "review_comments": read,
    }
