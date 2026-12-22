"""Optional self-hosted Gitea notification and Actions run adapter."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Callable, Optional


MAX_RESPONSE_BYTES = 20 * 1024 * 1024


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
    except (urllib.error.URLError, OSError) as exc:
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


def _run(item: dict, web_base: str) -> Optional[dict]:
    conclusion = str(item.get("conclusion") or "").lower()
    if conclusion not in ("success", "failure", "cancelled", "timed_out", "action_required"):
        return None
    repo = item.get("repository") or {}
    name = str(repo.get("full_name") or "")
    if not name:
        return None
    url = _web_url(item.get("html_url"), web_base)
    return {"id": f"gitea:r:{item.get('id')}", "repo": name, "type": "WorkflowRun",
        "title": str(item.get("display_title") or "Actions run")[:300], "reason": conclusion,
        "unread": 1, "updated_at": _time(item.get("updated_at") or item.get("run_started_at")),
        "last_read_at": None, "url": url, "api_url": "", "comment_url": "",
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
    rows.extend(r for item in runs["workflow_runs"] if (r := _run(item, web_base)))
    return rows
