"""Advanced GitHub backend, mounted by Hermes at ``/api/plugins/advanced-github/``.

Transport only: ``service.py`` does the work. Hermes mounts this file only when the plugin is in
``plugins.enabled``, and only for authenticated dashboard and Desktop clients.
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
import threading
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

_PKG = Path(__file__).resolve().parent.parent
_NAME = "advanced_github_backend"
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


@router.post("/act")
def act(body: Act) -> dict:
    return _service().act(body.thread, body.action)


@router.post("/read-all")
def read_all(body: ReadAll) -> dict:
    return _service().read_all(body.repo)


class Settings(BaseModel):
    values: dict = Field(default_factory=dict)


@router.get("/settings")
def get_settings() -> dict:
    return _service().settings_fields()


@router.post("/settings")
def post_settings(body: Settings) -> dict:
    if len(body.values) > 20:
        return {"ok": False, "message": "too many settings"}
    return _service().save_settings(body.values)


@router.post("/refresh")
def refresh() -> dict:
    return _service().refresh(force=True)
