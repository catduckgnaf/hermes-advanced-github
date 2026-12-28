"""Body-free PR activity snapshots and event detection for linked Kanban cards.

The caller supplies complete, successfully fetched collections.  Never advance a
snapshot after a partial GitHub response: doing so would silently lose events.
"""
from __future__ import annotations

from typing import Any

from . import core


def snapshot(pr: dict, reviews: list[dict], conversation: list[dict], inline: list[dict]) -> dict:
    """Normalize GitHub REST records without storing bodies, paths, or URLs."""
    head = str((pr.get("head") or {}).get("sha") or "").lower()
    if not core.HEAD_RE.fullmatch(head):
        raise ValueError("GitHub did not return a valid PR head")
    state = "merged" if pr.get("merged_at") else str(pr.get("state") or "").lower()
    if state not in ("open", "closed", "merged"):
        raise ValueError("GitHub did not return a PR state")
    events = {}
    for kind, records in (("review", reviews), ("conversation comment", conversation), ("inline comment", inline)):
        for item in records:
            identity = item.get("id")
            login = str((item.get("user") or {}).get("login") or "")
            if not isinstance(identity, int) or identity < 1 or not core.LOGIN_RE.fullmatch(login):
                raise ValueError("GitHub returned incomplete activity")
            event = {"kind": kind, "login": login}
            if kind == "review":
                status = str(item.get("state") or "").lower()
                if status == "pending":
                    continue
                if status not in ("approved", "changes_requested", "commented", "dismissed"):
                    raise ValueError("GitHub returned an unknown review state")
                event["state"] = status
            events[f"{kind}:{identity}"] = event
    return {"head": head, "state": state, "activity": events}


def changes(previous: dict | None, current: dict, login: str, review_accounts: list[str]) -> list[dict]:
    """Compare full snapshots. The first look is a silent baseline.

    CI is provided as ``ci`` (success, failure or pending), separately read for
    the exact head. New activity is keyed by GitHub's immutable numeric ID.
    """
    if previous is None:
        return []
    events = []
    head, ci = current["head"], current.get("ci", "")
    if ci in ("success", "failure") and (previous.get("head"), previous.get("ci")) != (head, ci):
        events.append({"kind": "ci", "state": ci, "head": head})
    if current["state"] in ("closed", "merged") and current["state"] != previous.get("state"):
        events.append({"kind": current["state"], "head": head})
    own = login.casefold()
    reviewers = {name.casefold() for name in review_accounts}
    old_activity = previous.get("activity") or {}
    for identity, item in (current.get("activity") or {}).items():
        author = item["login"].casefold()
        if identity in old_activity or (author == own and not (item["kind"] == "review" and author in reviewers)):
            continue
        events.append({**item, "head": head, "id": identity})
    return events
