"""GC keeps store interpreters a live venv's ``pyvenv.cfg`` home references.

Regression coverage for #169174: a generation venv is neither a facts owner
nor a launcher, so its shared base interpreter read as garbage and one sweep
broke every venv built on it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pm.cli import _gc_store
from pm.lock import Facts
from pm.store import Store


@pytest.fixture
def venv_gc_env(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    root = home / "hermes-agent"
    store = home / "tools"
    root.mkdir(parents=True)
    store.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_INSTALL_ROOT", str(root))
    monkeypatch.delenv("HERMES_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("HERMES_INSTALL_STATE_DIR", raising=False)
    if os.name == "nt":
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (store / "facts.json").write_text(
        json.dumps({"schema": 1, "packages": {"python": {"entry": "python-current"}}}),
        encoding="utf-8",
    )
    for name in ("python-old", "python-current", "python-orphan"):
        (store / name).mkdir()
    return home, root, store


def _venv(config: Path, home: Path) -> None:
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f"home = {home}\nversion = 3.14.9\n", encoding="utf-8")


def _base(store: Path, entry: str = "python-old") -> Path:
    # Windows records the entry itself; POSIX records its bin/.
    return store / entry if os.name == "nt" else store / entry / "bin"


@pytest.mark.parametrize("location", ["generation", "pm-runtime", "checkout"])
def test_gc_preserves_venv_base_interpreter(venv_gc_env, location):
    home, root, store = venv_gc_env
    config = {
        "generation": home / "installs/key/environments/gen/venv/pyvenv.cfg",
        "pm-runtime": home / "installs/key/pm-runtime/generations/gen/pyvenv.cfg",
        "checkout": root / "venv/pyvenv.cfg",
    }[location]
    _venv(config, _base(store))

    removed, kept = _gc_store(Store(store), Facts(store / "facts.json"))

    assert removed == 1 and kept == 2
    assert (store / "python-old").is_dir()
    assert not (store / "python-orphan").exists()


def test_gc_ignores_venv_built_on_foreign_interpreter(venv_gc_env, tmp_path):
    home, _, store = venv_gc_env
    # Same entry name under a sibling store: not this store's entry.
    _venv(home / "installs/key/environments/gen/venv/pyvenv.cfg",
          tmp_path / "other-tools" / "python-orphan")

    removed, kept = _gc_store(Store(store), Facts(store / "facts.json"))

    assert removed == 2 and kept == 1
    assert not (store / "python-orphan").exists()


@pytest.mark.platforms("windows")
def test_gc_normalizes_windows_verbatim_venv_home(venv_gc_env):
    from pm.filesystem import long_root

    home, _, store = venv_gc_env
    _venv(home / "installs/key/environments/gen/venv/pyvenv.cfg",
          long_root(store / "python-old"))

    removed, kept = _gc_store(Store(store), Facts(store / "facts.json"))

    assert removed == 1 and kept == 2
    assert (store / "python-old").is_dir()


def test_gc_aborts_when_a_venv_cannot_be_inspected(venv_gc_env, monkeypatch):
    home, _, store = venv_gc_env
    config = home / "installs/key/environments/gen/venv/pyvenv.cfg"
    _venv(config, _base(store))
    real_read_text = Path.read_text

    def unreadable(self, *args, **kwargs):
        if self == config:
            raise PermissionError("denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unreadable)

    with pytest.raises(OSError, match="Cannot inspect venv"):
        _gc_store(Store(store), Facts(store / "facts.json"))
    assert (store / "python-orphan").is_dir()  # Nothing was deleted.
