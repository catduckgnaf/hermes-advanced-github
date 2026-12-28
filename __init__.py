"""advanced-github: your GitHub notification inbox as its own page in Hermes Desktop.

GitHub has no webhook for notifications, so the gateway polls the Notifications API (conditional requests,
no faster than GitHub's ``X-Poll-Interval``) into a local mirror. The page (``desktop/plugin.js``, route
``/advanced-github``) reads it through ``dashboard/plugin_api.py`` and can open, mark read, mark done or
unsubscribe a thread, which goes straight back to GitHub. One CLI command; two hooks (the poll, and which session opened a pull request).
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import auto, cards, core, service

_last: dict[str, float] = {}  # per mirror path
_lock = threading.Lock()
TICK_SECONDS = 30


def _on_tick(dry_run: bool = False, **_: Any) -> None:
    """At most every ``TICK_SECONDS``, in a thread so a slow GitHub never holds the dispatcher."""
    if dry_run:
        return
    try:  # resolved here, in the hook's profile scope; the thread gets only finished values
        conf = core.settings()
        where = str(core.data_dir(conf))
    except Exception:
        return
    with _lock:
        if where in _last and time.monotonic() - _last[where] < TICK_SECONDS:
            return
        _last[where] = time.monotonic()
    try:
        mirror = core.Mirror(path=where, conf=conf)
    except Exception:
        return
    kept = Path(where) / "origins.db"  # as core.origins_path(), from the values resolved above
    threading.Thread(target=service.tick, name="advanced-github", daemon=True, kwargs={
        "mirror": mirror, "ledger": auto.Ledger(kept), "origins": core.Origins(kept),
        "cards_home": core.profile_home() if core.card_updates_enabled(conf) else None}).start()


def _cli_setup(parser: Any) -> None:
    sub = parser.add_subparsers(dest="gh_cmd", required=True)
    sub.add_parser("poll", help="Poll GitHub now and print the result")
    ls = sub.add_parser("list", help="List notifications from the local mirror")
    ls.add_argument("--all", action="store_true", help="Include read ones")
    sub.add_parser("status", help="Last poll, last error, unread count")
    ln = sub.add_parser("link", help="Report a pull request's activity on a Kanban card; without arguments, list the links")
    ln.add_argument("pull_request", nargs="?", help="owner/repo#N")
    ln.add_argument("card", nargs="?", help="Kanban card id")
    ln.add_argument("--board", default="", help="Kanban board (default: default)")


def _cli(args: Any) -> None:
    if args.gh_cmd == "poll":
        out = service.refresh(force=True)
        print(out.get("result") or out.get("message"))
        sys.exit(0 if out.get("ok") else 1)
    if args.gh_cmd == "link":
        if not args.pull_request:
            for row in cards.Links().all():
                print(f"{row['key']:<48} {row['card']} ({row['board']}) {len(json.loads(row['pending']))} pending")
            return
        try:
            print(cards.link_by_hand(args.pull_request, args.card or "", args.board))
        except Exception as exc:
            print(f"Not linked: {exc}")
            sys.exit(1)
        return
    with core.Mirror() as m:
        if args.gh_cmd == "status":
            st, n = m.status(), m.counts()
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st["last_ok"])) if st["last_ok"] else "never"
            print(f"login {st['login'] or '?'} · {n['unread']} unread of {n['total']} · last good poll {when}"
                  f" · every {st['interval']}s")
            if st["error"]:
                print(f"last error: {st['error']}")
            return
        rows = m.threads("all" if args.all else "unread")
    for t in rows:
        source = f"[{t['source']}] " if t.get("source") != "GitHub" else ""
        print(f"{source}{'*' if t['unread'] else ' '} {t['repo']:<40} {t['type']:<12} {t['reason']:<16} {t['title']}")
    if not rows:
        print("Nothing unread." if not args.all else "No notifications.")


def register(ctx: Any) -> None:
    ctx.register_hook("on_kanban_dispatch_tick", _on_tick)
    ctx.register_hook("post_tool_call", service.record_origin)
    ctx.register_cli_command(name="advanced-github", help="Your GitHub notifications: poll, list, status",
                             setup_fn=_cli_setup, handler_fn=_cli)
