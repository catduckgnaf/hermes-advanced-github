"""Body-free PR activity snapshots and event detection for linked Kanban cards.

The caller supplies complete, successfully fetched collections.  Never advance a
snapshot after a partial GitHub response: doing so would silently lose events.
"""
from __future__ import annotations

import re
from typing import Any

from . import core


CI_QUERY = """query($o: String!, $n: String!, $p: Int!) {
  repository(owner: $o, name: $n) { pullRequest(number: $p) {
    headRefOid commits(last: 1) { nodes { commit { oid statusCheckRollup { state } } } }
  } }
}"""


def _all_pages(mirror: Any, path: str) -> list[dict]:
    """Read every page; a failure or malformed response invalidates the whole look."""
    items = []
    for page in range(1, 1001):
        _, _, batch = mirror._call("GET", f"{path}?per_page=100&page={page}")
        if not isinstance(batch, list) or any(not isinstance(item, dict) for item in batch):
            raise core.GitHubError("GitHub returned incomplete PR activity")
        items.extend(batch)
        if len(batch) < 100:
            return items
    raise core.GitHubError("GitHub PR activity exceeded the page limit")


def fetch_snapshot(mirror: Any, repo: str, number: int) -> dict:
    """Read a linked PR and complete activity; fail rather than baseline partial data."""
    if not core.REPO_RE.fullmatch(repo) or not isinstance(number, int) or number < 1:
        raise ValueError("Invalid pull request")
    _, _, pr = mirror._call("GET", f"/repos/{repo}/pulls/{number}")
    if not isinstance(pr, dict):
        raise core.GitHubError("GitHub did not return the PR")
    prefix = f"/repos/{repo}"
    reviews = _all_pages(mirror, f"{prefix}/pulls/{number}/reviews")
    conversation = _all_pages(mirror, f"{prefix}/issues/{number}/comments")
    inline = _all_pages(mirror, f"{prefix}/pulls/{number}/comments")
    current = snapshot(pr, reviews, conversation, inline)
    owner, name = repo.split("/", 1)
    answer = mirror._graphql(CI_QUERY, {"o": owner, "n": name, "p": number})
    node = ((answer.get("repository") or {}).get("pullRequest") or {})
    commits = ((node.get("commits") or {}).get("nodes") or [])
    commit = ((commits[-1] or {}).get("commit") or {}) if commits else {}
    if node.get("headRefOid") != current["head"] or commit.get("oid") != current["head"]:
        raise core.GitHubError("PR head changed or CI head was unavailable")
    rollup = (commit.get("statusCheckRollup") or {}).get("state") or ""
    current["ci"] = core.CI.get(rollup, "")
    return current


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
                submitted = item.get("submitted_at")
                if isinstance(submitted, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", submitted):
                    event["submitted_at"] = submitted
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


def overlaps_wait(event: dict, wait: dict, board: str, card_id: str) -> bool:
    """Whether a scheduled Advanced Kanban wait reports this precise event.

    A commit-only CI wait is identified by repository and exact head; review and
    merge waits require a PR number. Conversation and inline comments are never
    covered by those waits.
    """
    if wait.get("board") != board or wait.get("task_id") != card_id:
        return False
    observed, created = event.get("observed_at"), wait.get("created")
    if not isinstance(observed, (int, float)) or not isinstance(created, (int, float)) or observed < created:
        return False
    # Observation is only an upper bound on occurrence; callers must also handle
    # the wait lifecycle and prove that the wait reports the particular event.
    repo, separator, number = str(event.get("pr") or "").rpartition("#")
    if not separator or not number.isdigit() or str(wait.get("repo") or "").casefold() != repo.casefold():
        return False
    pr = wait.get("pr")
    if pr is not None and str(pr) != number:
        return False
    kind = wait.get("kind")
    if kind == "ci" and event.get("kind") == "ci":
        sha = str(wait.get("sha") or "").lower()
        head = str(event.get("head") or "").lower()
        return bool(re.fullmatch(r"[0-9a-f]{7,40}", sha) and core.HEAD_RE.fullmatch(head) and head.startswith(sha))
    if pr is None:
        return False
    if kind == "review":
        if event.get("kind") != "review":
            return event.get("kind") in ("merged", "closed")
        # A review observed after registration may still have been submitted
        # before the wait. Missing or invalid submission times are not evidence.
        from datetime import datetime, timezone
        try:
            submitted = datetime.strptime(event.get("submitted_at", ""), "%Y-%m-%dT%H:%M:%SZ")
            return submitted.replace(tzinfo=timezone.utc).timestamp() > created
        except (ValueError, TypeError, OverflowError):
            return False
    return kind == "merged" and event.get("kind") in ("merged", "closed")


def batch_comment(batch: dict) -> str:
    """Render only validated facts, with a stable marker for crash recovery."""
    import re
    batch_id = batch.get("id", "")
    if not re.fullmatch(r"[0-9a-f]{32}", batch_id):
        raise ValueError("invalid batch id")
    lines = [f"Advanced GitHub activity [{batch_id}]"]
    for event in batch["events"]:
        key, head, kind = event.get("pr", ""), event.get("head", ""), event.get("kind", "")
        repo, separator, number = key.rpartition("#")
        if not separator or not core.REPO_RE.fullmatch(repo) or not number.isdigit() or not core.HEAD_RE.fullmatch(head):
            raise ValueError("invalid PR activity")
        if kind == "ci" and event.get("state") in ("success", "failure"):
            description = "CI " + event["state"]
        elif kind in ("closed", "merged"):
            description = kind
        elif kind in ("review", "conversation comment", "inline comment") and core.LOGIN_RE.fullmatch(event.get("login", "")):
            description = kind + " by " + event["login"]
            if kind == "review":
                state = event.get("state", "")
                if state not in ("approved", "changes_requested", "commented", "dismissed"):
                    raise ValueError("invalid review state")
                description += " (" + state + ")"
        else:
            raise ValueError("invalid event")
        lines.append(f"- {key} {head[:7]}: {description}")
    lines.append("Read the pull request live before acting.")
    return "\n".join(lines)


def deliver_batch(origins: Any, kb: Any, conn: Any, board: str, card_id: str, profile: str) -> bool:
    """Deliver one frozen batch, recovering a post interrupted before acknowledgement.

    The caller serializes delivery with the capture lock and handles scheduled wait
    suppression before calling this function. This function never changes task status.
    """
    try:
        task = kb.get_task(conn, card_id)
        if task is None:
            return False
        closed = task.status in ("done", "archived")
        # A completed card must not receive a new comment or freeze new events.
        # Still acknowledge a prior post if the process died before its ack.
        batch = (origins.existing_card_batch(board, card_id, profile) if closed
                 else origins.freeze_card_batch(board, card_id, profile))
        if not batch:
            return False
        text = batch_comment(batch)
        marker = text.split("\n", 1)[0]
        seen = any(comment.author == "advanced-github" and
                   (comment.body or "").split("\n", 1)[0] == marker
                   for comment in kb.list_comments(conn, card_id))
        if not seen:
            if closed:
                return origins.return_card_batch(board, card_id, profile, batch["id"])
            result = kb.add_comment(conn, card_id, "advanced-github", text)
            if result is False:
                return False
        return origins.acknowledge_card_batch(board, card_id, profile, batch["id"])
    except Exception:
        return False

