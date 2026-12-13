"""Configured models extend built-in picker rows."""

from unittest.mock import patch

from hermes_cli.model_switch import list_authenticated_providers


def _provider_rows(entry, *, max_models=None, picker=False):
    from hermes_cli.model_switch_providers import list_picker_providers

    list_rows = list_picker_providers if picker else list_authenticated_providers
    with (
        patch(
            "agent.models_dev.fetch_models_dev",
            return_value={"deepseek": {"env": ["DEEPSEEK_API_KEY"], "name": "DeepSeek"}},
        ),
        patch(
            "agent.models_dev.PROVIDER_TO_MODELS_DEV",
            {"deepseek": "deepseek"},
        ),
        patch(
            "hermes_cli.models.cached_provider_model_ids",
            return_value=["live-a", "shared"],
        ),
        patch("hermes_cli.providers.HERMES_OVERLAYS", {}),
        patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-key"}),
    ):
        rows = list_rows(
            current_provider="deepseek",
            user_providers={"deepseek": entry},
            max_models=max_models,
        )
    return rows


def _provider_row(configured_models, *, max_models=None, **entry):
    rows = _provider_rows({"models": configured_models, **entry}, max_models=max_models)
    return next(row for row in rows if row["slug"] == "deepseek")


def test_configured_models_precede_and_deduplicate_discovered_models():
    row = _provider_row({"configured-x": {}, "shared": {}})

    assert row["models"] == ["configured-x", "shared", "live-a"]
    assert row["total_models"] == 3


def test_discover_models_false_pins_row_to_configured_models():
    """#169455: discover_models: false must not merge the discovered catalog."""
    row = _provider_row(["configured-x"], discover_models=False)

    assert row["models"] == ["configured-x"]
    assert row["total_models"] == 1


def test_discover_models_false_with_no_models_shows_none():
    row = _provider_row([], discover_models=False)

    assert row["models"] == []
    assert row["total_models"] == 0


def test_picker_drops_empty_pinned_row():
    rows = _provider_rows({"models": [], "discover_models": False}, picker=True)

    assert all(row["slug"] != "deepseek" for row in rows)


