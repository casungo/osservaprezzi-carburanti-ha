"""Fixtures for real Home Assistant contract tests."""

from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path

import pytest

pytest_plugins = (
    ("pytest_homeassistant_custom_component",)
    if find_spec("pytest_homeassistant_custom_component") is not None
    else ()
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Allow Home Assistant to load this repository's custom integration."""


@pytest.fixture(autouse=True)
def clean_shared_csv_cache(request: pytest.FixtureRequest) -> object:
    """Keep CSV cache files isolated across Home Assistant tests."""

    def _cleanup() -> None:
        if "hass" not in request.fixturenames:
            return
        hass = request.getfixturevalue("hass")
        storage_dir = Path(hass.config.path(".storage"))
        for name in (
            "osservaprezzi_carburanti_cache.json",
            "osservaprezzi_carburanti_cache_metadata.json",
        ):
            (storage_dir / name).unlink(missing_ok=True)

    _cleanup()
    yield
    _cleanup()
