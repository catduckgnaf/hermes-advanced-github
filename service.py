"""What the page, the CLI and the gateway hook ask for, on top of the mirror. Never raises to a caller that
renders a page: GitHub errors become ``{"ok": False, "message": ...}`` or the ``error`` field."""
from __future__ import annotations

import logging
from typing import Any, Optional

from . import core

log = logging.getLogger("advanced-github")


def broadcast() -> None:
    """``plugin.advanced-github.changed`` to connected Desktop windows; the page also polls."""
    try:
        from hermes_cli.plugin_events import broadcast_plugin_event
        broadcast_plugin_event(core.PLUGIN, "changed", {})
    except Exception:
        pass


def refresh(force: bool = False, mirror: Optional[core.Mirror] = None) -> dict:
    """Poll when due (or now, with ``force``). Broadcasts when the inbox changed."""
    own = mirror is None
    m = mirror or core.Mirror()
    try:
        try:
            how = m.poll(force=force)
        except core.GitHubError as exc:
            return {"ok": False, "message": str(exc)}
        if how == "changed":
            broadcast()
        return {"ok": True, "result": how}
    finally:
        if own:
            m.close()


def items(view: str = "unread", category: str = "all", mirror: Optional[core.Mirror] = None) -> dict:
    """Everything the page shows: inbox threads (``unread`` or ``all``, one category), unread counts per
    category, open pull requests and poll status. Polls first when due, so an open page stays current even
    where the gateway hook does not run."""
    own = mirror is None
    m = mirror or core.Mirror()
    try:
        refresh(mirror=m)
        category = category if category in core.CATEGORIES else "all"
        return {**m.counts(), **m.status(), "view": view, "category": category,
                "categories": [{"id": k, "label": v} for k, v in core.CATEGORIES.items()],
                "threads": m.threads("all" if view == "all" else "unread", category),
                "pull_requests": m.pull_requests()}
    finally:
        if own:
            m.close()


def act(thread: str, action: str, mirror: Optional[core.Mirror] = None) -> dict:
    own = mirror is None
    m = mirror or core.Mirror()
    try:
        try:
            out = m.act(thread, action)
        except core.GitHubError as exc:
            return {"ok": False, "message": str(exc)}
        if out.get("ok"):
            broadcast()
        return out
    finally:
        if own:
            m.close()


def read_all(repo: Optional[str] = None, mirror: Optional[core.Mirror] = None) -> dict:
    own = mirror is None
    m = mirror or core.Mirror()
    try:
        try:
            out = m.read_all(repo)
        except core.GitHubError as exc:
            return {"ok": False, "message": str(exc)}
        if out.get("ok"):
            broadcast()
        return out
    finally:
        if own:
            m.close()


LABELS = {"poll_seconds": "Poll interval (seconds)", "max_threads": "Notifications kept",
          "shared_mirror": "Share one mirror across profiles"}


def settings_view() -> dict:
    """The active profile's settings and whether its token is set, read only. Editing happens in Hermes'
    own Settings ▸ Plugins form (the page links there), so this plugin never writes config or secrets."""
    try:
        conf = core.settings()
        where = str(core.data_dir(conf))
    except Exception as exc:
        return {"ok": False, "message": f"settings unavailable: {exc}"}
    return {"ok": True, "token_set": bool(core.env_token()), "mirror": where,
            "fields": [{"key": k, "label": v, "value": conf.get(k)} for k, v in LABELS.items()]}


def tick(mirror: Optional[core.Mirror] = None, **_: Any) -> None:
    """Gateway hook: poll when due. ``mirror`` is built by the caller in the hook's profile scope, so a worker
    thread never reads another profile's config or token. Never raises."""
    try:
        refresh(mirror=mirror)
    except Exception as exc:
        log.debug("advanced-github poll failed: %s", exc)
    finally:
        if mirror is not None:
            mirror.close()
