"""Advanced GitHub backend, mounted by Hermes at ``/api/plugins/advanced-github/``.

Transport only: ``service.py`` does the work. Hermes mounts this file only when the plugin is in
``plugins.enabled``, and only for authenticated dashboard and Desktop clients.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import sys
import threading
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

_PKG = Path(__file__).resolve().parent.parent
# One name per install: a process that serves several profiles can mount more than one copy of this plugin.
_NAME = "advanced_github_backend_" + hashlib.sha256(str(_PKG).encode()).hexdigest()[:12]
_lock = threading.Lock()

router = APIRouter()


def _service() -> Any:
    """This package's ``service`` module: the live plugin's when Hermes loaded it in this process, else a copy
    of the package loaded by path."""
    target = (_PKG / "service.py").resolve()
    for mod in list(sys.modules.values()):
        try:
            if getattr(mod, "items", None) and getattr(mod, "tick", None) and Path(mod.__file__).resolve() == target:
                return mod
        except (TypeError, OSError, AttributeError):
            continue
    with _lock:
        if _NAME not in sys.modules:
            spec = importlib.util.spec_from_file_location(_NAME, _PKG / "__init__.py",
                                                          submodule_search_locations=[str(_PKG)])
            pkg = importlib.util.module_from_spec(spec)
            sys.modules[_NAME] = pkg
            try:
                spec.loader.exec_module(pkg)
            except BaseException:
                sys.modules.pop(_NAME, None)
                raise
        return importlib.import_module(f"{_NAME}.service")


class Act(BaseModel):
    thread: str = Field(min_length=1, max_length=24)
    action: str = Field(min_length=1, max_length=8)


class ReadAll(BaseModel):
    repo: Optional[str] = Field(default=None, max_length=200)


# Plain ``def`` routes: FastAPI runs them in its thread pool, since they call GitHub.

@router.get("/items")
def items(view: str = "unread", category: str = "all") -> dict:
    return _service().items(view=view, category=category)


@router.get("/comments")
def comments(repo: str, number: int, thread: Optional[str] = None) -> dict:
    return _service().comments(repo, number, thread)


class ReplyReq(BaseModel):
    repo: str = Field(min_length=3, max_length=140)
    number: int = Field(ge=1, le=10_000_000)
    body: str = Field(min_length=1, max_length=65_536)
    login: str = Field(max_length=64)
    comment: Optional[int] = Field(default=None, ge=1)
    thread: Optional[str] = Field(default=None, max_length=24)


# User invoked only: the page's Post button sends the text typed there.

@router.post("/reply")
def reply(body: ReplyReq) -> dict:
    return _service().reply(body.repo, body.number, body.body, body.login, body.comment, body.thread)


@router.post("/act")
def act(body: Act) -> dict:
    return _service().act(body.thread, body.action)


class PrVisibility(BaseModel):
    keys: list[str] = Field(max_length=1000)
    hidden: bool


@router.post("/pr-visibility")
def pr_visibility(body: PrVisibility) -> dict:
    return _service().pr_visibility(body.keys, body.hidden)


@router.post("/read-all")
def read_all(body: ReadAll) -> dict:
    return _service().read_all(body.repo)


@router.get("/settings")
def get_settings() -> dict:
    return _service().settings_view()


@router.post("/refresh")
def refresh() -> dict:
    return _service().refresh(force=True)


class PrRef(BaseModel):
    repo: str = Field(min_length=3, max_length=140)
    number: int = Field(ge=1, le=10_000_000)
    account: Optional[str] = Field(default=None, max_length=40)


# These two only plan: they return the prompt and where to send it. The page sends it; nothing is posted to GitHub
# here and no credential passes through.

@router.post("/review-plan")
def review_plan(body: PrRef) -> dict:
    return _service().review_plan(body.repo, body.number, body.account)


@router.post("/agent-plan")
def agent_plan(body: PrRef) -> dict:
    return _service().agent_plan(body.repo, body.number)


class RunStart(BaseModel):
    action: str = Field(pattern="^(review|work)$")
    repo: str = Field(min_length=3, max_length=140)
    number: int = Field(ge=1, le=10_000_000)
    account: Optional[str] = Field(default=None, max_length=40)
    retry: bool = False
    confirmed: bool = False


class RunReport(BaseModel):
    run: str = Field(min_length=3, max_length=40)
    state: Optional[str] = Field(default=None, max_length=12)
    detail: Optional[str] = Field(default=None, max_length=400)
    profile: Optional[str] = Field(default=None, max_length=64)
    session_id: Optional[str] = Field(default=None, max_length=160)
    admission_id: Optional[str] = Field(default=None, max_length=160)
    sending: bool = False


class RunRef(BaseModel):
    run: str = Field(min_length=3, max_length=40)


# Review and Work on comments run detached. /run-start plans and opens one run per action, pull request and head;
# the page sends the returned prompt through the gateway's session API and reports back with /run-report.
# Nothing here posts to GitHub and no credential passes through.

@router.post("/run-start")
def run_start(body: RunStart) -> dict:
    return _service().run_start(body.action, body.repo, body.number, body.account, body.retry,
                                confirmed=body.confirmed)


class ChatRef(BaseModel):
    repo: str = Field(min_length=3, max_length=140)
    number: int = Field(ge=1, le=10_000_000)
    head: str = Field(min_length=40, max_length=40)
    profile: str = Field(min_length=1, max_length=64)
    session_id: str = Field(min_length=1, max_length=160)
    sent: Optional[bool] = None
    forget: bool = False


class BulkItems(BaseModel):
    items: list[dict] = Field(min_length=1, max_length=10)


@router.post("/open-items")
def open_items(body: BulkItems) -> dict:
    return _service().open_items_prompt(body.items)


# Review locally: /local-review plans a visible chat and /local-review-record remembers it. Neither writes to GitHub.

@router.post("/local-review")
def local_review(body: PrRef) -> dict:
    return _service().local_review(body.repo, body.number)


@router.post("/local-review-record")
def local_review_record(body: ChatRef) -> dict:
    return _service().local_review_record(body.repo, body.number, body.head, body.profile, body.session_id,
                                          body.sent, body.forget)


@router.get("/runs")
def runs_active() -> dict:
    return _service().run_active()


@router.post("/run-report")
def run_report(body: RunReport) -> dict:
    return _service().run_report(body.run, body.state, body.detail, body.profile, body.session_id, body.admission_id, body.sending)


@router.post("/run-cancel")
def run_cancel(body: RunRef) -> dict:
    return _service().run_cancel(body.run)


class MergeReq(BaseModel):
    repo: str = Field(min_length=3, max_length=140)
    number: int = Field(ge=1, le=10_000_000)
    head: str = Field(min_length=40, max_length=40)
    confirmed: bool = False


# Merge is user invoked only: /merge-check reads, /merge needs the confirmed flag the page sets from its dialog.

@router.post("/merge-check")
def merge_check(body: PrRef) -> dict:
    return _service().merge_check(body.repo, body.number)


@router.post("/merge")
def merge(body: MergeReq) -> dict:
    return _service().merge_pr(body.repo, body.number, body.head, body.confirmed)


class AutoKey(BaseModel):
    key: str = Field(min_length=10, max_length=260)


class AutoAck(BaseModel):
    key: str = Field(min_length=10, max_length=260)
    ok: bool = False
    detail: str = Field(default="", max_length=300)


# Opt-in automation (off until ``auto_repos`` lists a repository). /auto-next hands the page the review and work
# sends that are due, each claimed once; /auto-ack records how a send went. Merging is done by the gateway hook, never here.

@router.post("/auto-next")
def auto_next() -> dict:
    return _service().auto_next()


@router.post("/auto-verify")
def auto_verify(body: AutoKey) -> dict:
    return _service().auto_verify(body.key)


@router.post("/auto-run")
def auto_run(body: AutoKey) -> dict:
    return _service().auto_run(body.key)


@router.post("/auto-ack")
def auto_ack(body: AutoAck) -> dict:
    return _service().auto_ack(body.key, body.ok, body.detail)
