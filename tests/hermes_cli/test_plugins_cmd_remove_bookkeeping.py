"""``plugins remove`` (CLI, dashboard, ``plugins.manage`` RPC) leaves no config residue and never
follows a symlink (#54336, plugin-scan L2-F1/F2/F5).

Real removal core against a temp HERMES_HOME; the RPC path goes through ``tui_gateway.server``.
"""

from __future__ import annotations

import json

import pytest
import hermes_yaml as yaml

from hermes_cli import plugins_cmd
from tui_gateway import server


def _write_plugin(root, rel, name, extra=""):
    d = root / rel
    d.mkdir(parents=True)
    (d / "plugin.yaml").write_text(f"name: {name}\nversion: '1.0'\n{extra}", encoding="utf-8")
    (d / "__init__.py").write_text("def register(ctx):\n    pass\n", encoding="utf-8")
    return d


@pytest.fixture
def home(tmp_path, monkeypatch):
    hermes_home = tmp_path / "hermes-home"
    (hermes_home / "plugins").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    import hermes_constants
    hermes_constants._default_hermes_root_memo = None
    return hermes_home


def _write_desktop_copy(home, name, source=None):
    """A ``desktop-plugins/<name>/`` folder; *source* makes it package-owned (the marker a unified
    package's copy carries), ``None`` leaves it standalone."""
    d = home / "desktop-plugins" / name
    d.mkdir(parents=True)
    (d / "plugin.js").write_text("export default {}\n", encoding="utf-8")
    if source is not None:
        (d / ".hermes-package.json").write_text(
            json.dumps({"package": name, "source": str(source), "sourceMtimeMs": 0}), encoding="utf-8")
    return d


def _config(home):
    return yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}


def test_remove_forgets_every_config_trace_and_resets_the_memory_provider(home):
    """After an uninstall, plugins.enabled/disabled/entries no longer name the plugin (a reinstall
    must start from the "Enable now?" decision) and a ``memory.provider`` pointing at it is reset —
    otherwise the next agent init re-clones the provider from the catalog, undoing the uninstall."""
    _write_plugin(home / "plugins", "fakemem", "fakemem", "kind: exclusive\n")
    (home / "config.yaml").write_text(yaml.safe_dump({
        "plugins": {"enabled": ["fakemem", "keep-me"], "disabled": ["other"],
                    "entries": {"fakemem": {"allow_tool_override": True}, "keep-me": {}}},
        "memory": {"provider": "fakemem"},
    }), encoding="utf-8")

    resp = server.handle_request({"id": "1", "method": "plugins.manage",
                                  "params": {"action": "remove", "name": "fakemem"}})

    assert resp["result"] == {"ok": True, "name": "fakemem", "cleared_memory_provider": True}
    assert not (home / "plugins" / "fakemem").exists()
    cfg = _config(home)
    assert cfg["plugins"]["enabled"] == ["keep-me"] and cfg["plugins"]["disabled"] == ["other"]
    assert cfg["plugins"]["entries"] == {"keep-me": {}}
    assert not cfg["memory"]["provider"]


def test_remove_clears_the_toolset_of_a_plugin_without_provides_tools(home):
    """``remove`` drops the plugin's toolset from a saved ``platform_toolsets`` list even when
    plugin.yaml never declared ``provides_tools``; otherwise ``hermes config check`` warns about an
    unknown toolset forever."""
    from tools.registry import registry

    d = _write_plugin(home / "plugins", "zznodecl", "zznodecl")
    (d / "__init__.py").write_text(
        "def register(ctx):\n"
        "    ctx.register_tool(name='zznodecl_tool', toolset='zznodecl_ts', handler=lambda args, **kw: '{}',\n"
        "                      schema={'name': 'zznodecl_tool', 'description': 'probe',\n"
        "                              'parameters': {'type': 'object', 'properties': {}}})\n",
        encoding="utf-8")
    (home / "config.yaml").write_text(yaml.safe_dump({
        "plugins": {"enabled": ["zznodecl"]},
        "platform_toolsets": {"cli": ["hermes-cli", "zznodecl_ts"], "telegram": ["hermes-telegram"]},
    }), encoding="utf-8")
    try:
        assert plugins_cmd.dashboard_remove_user_plugin("zznodecl")["ok"] is True
    finally:
        registry.deregister("zznodecl_tool")

    assert _config(home)["platform_toolsets"] == {"cli": ["hermes-cli"], "telegram": ["hermes-telegram"]}


def test_remove_of_a_symlink_inside_the_plugins_dir_unlinks_only_the_link(home):
    """A dev alias pointing at a sibling install resolves INSIDE the plugins dir, so the containment
    check passes; removing the alias must not delete the sibling (or its install metadata)."""
    victim = _write_plugin(home / "plugins", "victim", "victim")
    (home / "plugins" / "alias").symlink_to(victim, target_is_directory=True)
    (home / "plugins" / ".install-metadata.json").write_text('{"victim": {"pinned_sha": "%s"}}' % ("a" * 40),
                                                             encoding="utf-8")
    (home / "config.yaml").write_text("plugins:\n  enabled: [victim]\n", encoding="utf-8")

    result = plugins_cmd.dashboard_remove_user_plugin("alias")

    assert result == {"ok": True, "name": "alias"}
    assert not (home / "plugins" / "alias").is_symlink()
    assert (victim / "plugin.yaml").exists()
    assert "victim" in (home / "plugins" / ".install-metadata.json").read_text(encoding="utf-8")
    assert _config(home)["plugins"]["enabled"] == ["victim"]


def test_remove_deletes_the_matching_package_owned_desktop_copy(home):
    """#169732: removing a unified package left its Desktop copy (plugin.js + marker) behind, so the
    composer button stayed live. The copy whose marker points at the removed package goes with it."""
    pkg = _write_plugin(home / "plugins", "voicey", "voicey")
    (pkg / "desktop").mkdir()
    (pkg / "desktop" / "plugin.js").write_text("export default {}\n", encoding="utf-8")
    copy = _write_desktop_copy(home, "voicey", source=pkg / "desktop")
    (home / "config.yaml").write_text("plugins:\n  enabled: [voicey]\n", encoding="utf-8")

    result = plugins_cmd.dashboard_remove_user_plugin("voicey")

    assert result["ok"] is True
    assert result["removed_desktop_copy"] == str(copy)
    assert not pkg.exists() and not copy.exists()


def test_remove_preserves_a_desktop_copy_owned_by_another_source(home):
    """A copy taken from another profile's package of the same name keeps following that package;
    removing this profile's install must not delete it."""
    _write_plugin(home / "plugins", "voicey", "voicey")
    other = home / "profiles" / "work" / "plugins" / "voicey" / "desktop"
    other.mkdir(parents=True)
    (other / "plugin.js").write_text("export default {}\n", encoding="utf-8")
    copy = _write_desktop_copy(home, "voicey", source=other)
    (home / "config.yaml").write_text("plugins:\n  enabled: [voicey]\n", encoding="utf-8")

    result = plugins_cmd.dashboard_remove_user_plugin("voicey")

    assert result["ok"] is True and "removed_desktop_copy" not in result
    assert (copy / "plugin.js").exists() and (copy / ".hermes-package.json").exists()


def test_remove_preserves_a_standalone_desktop_plugin(home):
    """A marker-less desktop-plugins folder is the user's own standalone plugin, not this package's
    half, even when the names collide."""
    _write_plugin(home / "plugins", "voicey", "voicey")
    copy = _write_desktop_copy(home, "voicey")
    (home / "config.yaml").write_text("plugins:\n  enabled: [voicey]\n", encoding="utf-8")

    result = plugins_cmd.dashboard_remove_user_plugin("voicey")

    assert result["ok"] is True and "removed_desktop_copy" not in result
    assert (copy / "plugin.js").exists()


def test_remove_reports_a_desktop_copy_it_cannot_delete(home, monkeypatch):
    """On Windows a running Desktop can hold the copy's files. The backend still goes, but the
    result names the pending cleanup instead of reporting a silent success."""
    pkg = _write_plugin(home / "plugins", "voicey", "voicey")
    (pkg / "desktop").mkdir()
    (pkg / "desktop" / "plugin.js").write_text("export default {}\n", encoding="utf-8")
    copy = _write_desktop_copy(home, "voicey", source=pkg / "desktop")
    (home / "config.yaml").write_text("plugins:\n  enabled: [voicey]\n", encoding="utf-8")
    real_rmtree = plugins_cmd.rmtree_readonly

    def locked(path, *args, **kwargs):
        if "desktop-plugins" in str(path):
            raise PermissionError("file in use")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(plugins_cmd, "rmtree_readonly", locked)

    result = plugins_cmd.dashboard_remove_user_plugin("voicey")

    assert result["ok"] is True
    assert result["desktop_cleanup_pending"] == str(copy)
    assert not pkg.exists() and (copy / "plugin.js").exists()


def test_remove_of_a_symlink_alias_deletes_its_own_desktop_copy(home):
    """The alias was the installed entry its Desktop copy was taken from (marker source under the
    alias path), so that copy goes; the sibling it pointed at stays installed."""
    victim = _write_plugin(home / "plugins", "victim", "victim")
    (home / "plugins" / "alias").symlink_to(victim, target_is_directory=True)
    copy = _write_desktop_copy(home, "alias", source=home / "plugins" / "alias" / "desktop")
    (home / "config.yaml").write_text("plugins:\n  enabled: [victim]\n", encoding="utf-8")

    result = plugins_cmd.dashboard_remove_user_plugin("alias")

    assert result["ok"] is True and result["removed_desktop_copy"] == str(copy)
    assert not copy.exists() and (victim / "plugin.yaml").exists()
