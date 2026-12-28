"""Profile isolation, untrusted text, regex cost and version checks asked for by the plugin catalog rules."""
import importlib.util
import json
import re
import shutil
import sys
import time
import types
from pathlib import Path

import pytest

plugin = sys.modules["advanced_github"]
core, service, auto = plugin.core, plugin.service, plugin.auto
ROOT = Path(__file__).resolve().parents[1]


def _install(folder: Path, mark: str):
    """A copy of the plugin in ``folder`` and its ``dashboard/plugin_api.py``, loaded by path as Hermes does."""
    folder.mkdir()
    for path in ROOT.glob("*.py"):
        shutil.copy(path, folder / path.name)
    (folder / "dashboard").mkdir()
    shutil.copy(ROOT / "dashboard" / "plugin_api.py", folder / "dashboard" / "plugin_api.py")
    with (folder / "service.py").open("a") as fh:
        fh.write(f"\nINSTALL = {mark!r}\n")
    spec = importlib.util.spec_from_file_location(f"plugin_api_{mark}", folder / "dashboard" / "plugin_api.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    return api


def test_two_installs_in_one_process_each_get_their_own_service(tmp_path, monkeypatch):
    class Router:  # the routes are not called here, so the web framework is not needed
        def get(self, _path):
            return lambda fn: fn
        post = get

    monkeypatch.setitem(sys.modules, "fastapi", types.SimpleNamespace(APIRouter=Router))
    monkeypatch.setitem(sys.modules, "pydantic", types.SimpleNamespace(BaseModel=object, Field=lambda *a, **k: None))
    before = set(sys.modules)
    try:
        one, two = _install(tmp_path / "one", "one"), _install(tmp_path / "two", "two")
        assert one._service().INSTALL == "one"
        assert two._service().INSTALL == "two"
        assert one._service() is one._service()
    finally:
        for name in set(sys.modules) - before:
            if name.startswith("advanced_github_backend"):
                del sys.modules[name]


def test_the_hook_hands_automation_its_own_profile_s_ledger_and_origins(tmp_path, monkeypatch):
    home = tmp_path / "profiles" / "work" / "plugin-data" / "advanced-github"
    seen = {}
    monkeypatch.setattr(core, "settings", lambda: {**core.DEFAULTS, "auto_repos": "catduck/app:work"})
    monkeypatch.setattr(core, "data_dir", lambda conf=None: home)
    monkeypatch.setattr(service, "refresh", lambda **_: {"ok": True})
    monkeypatch.setattr(auto, "run_pass", lambda m, ledger=None, origins=None, force=False: seen.update(
        ledger=ledger, origins=origins))

    class Worker:  # what a new thread sees: the hook's profile scope is gone
        def __init__(self, target, kwargs, **_):
            self.go = lambda: target(**kwargs)

        def start(self):
            def lost(*_a, **_k):
                raise AssertionError("resolved in the worker thread")
            with monkeypatch.context() as scope:
                scope.setattr(core, "settings", lost)
                scope.setattr(core, "data_dir", lost)
                self.go()

    monkeypatch.setattr(plugin.threading, "Thread", Worker)
    monkeypatch.setattr(plugin, "_last", {})
    plugin._on_tick()
    assert isinstance(seen["ledger"], auto.Ledger) and seen["ledger"].path == home / "origins.db"
    assert isinstance(seen["origins"], core.Origins) and seen["origins"].path == home / "origins.db"


@pytest.mark.parametrize("command, found", [
    ("\n" * 100_000, False),
    ("\n" * 100_000 + "gh pr list", False),
    ("\n" * 100_000 + "gh pr create --draft", True),
    ("A=1\n" * 20_000 + "gh pr list", False),
    ("cd app &&\n\n  gh pr create", True),
    ("cd app\r\ngh pr create", True),
    ("(TOKEN=x\tgh  pr  create)", True),
])
def test_looking_for_gh_pr_create_stays_fast_on_a_long_command(command, found):
    # Quadratic matching takes far longer than this on these inputs; linear matching takes milliseconds.
    started = time.monotonic()
    out = core.pr_created_by("terminal", {"command": command}, "https://github.com/catduck/app/pull/7")
    assert time.monotonic() - started < 3
    assert out == (("catduck/app", 7) if found else None)


def test_dashboard_manifest_has_the_plugin_version():
    version = re.search(r"(?m)^version: (\S+)$", (ROOT / "plugin.yaml").read_text()).group(1)
    assert json.loads((ROOT / "dashboard" / "manifest.json").read_text())["version"] == version
