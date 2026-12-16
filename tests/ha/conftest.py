"""Fixtures for real Home Assistant contract tests."""

from __future__ import annotations

import logging
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

pytest_plugins = (
    ("pytest_homeassistant_custom_component",)
    if find_spec("pytest_homeassistant_custom_component") is not None
    else ()
)


@pytest.fixture(autouse=True)
def fail_on_ha_frame_warnings(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Fail contract tests that emit Home Assistant frame warnings."""
    logger = "homeassistant.helpers.frame"
    caplog.set_level(logging.WARNING, logger=logger)
    yield
    warnings = [
        record.getMessage()
        for phase in ("setup", "call", "teardown")
        for record in caplog.get_records(phase)
        if record.name == logger and record.levelno >= logging.WARNING
    ]
    if warnings:
        pytest.fail("Home Assistant frame warnings:\n" + "\n".join(warnings))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    fail_on_ha_frame_warnings: None, enable_custom_integrations: None
) -> None:
    """Allow Home Assistant to load this repository's custom integration."""


@pytest.fixture
def hass_config_dir(tmp_path: Path) -> str:
    """Isolate Home Assistant config and .storage per test run."""
    (tmp_path / ".storage").mkdir(parents=True, exist_ok=True)
    return str(tmp_path)


@pytest.fixture(autouse=True)
def clean_shared_csv_cache(
    fail_on_ha_frame_warnings: None, request: pytest.FixtureRequest
) -> Iterator[None]:
    """Keep CSV cache files isolated across Home Assistant tests."""

    def _cleanup(*, ensure_dir: bool = False) -> None:
        if "hass" not in request.fixturenames:
            return
        hass = request.getfixturevalue("hass")
        storage_dir = Path(hass.config.path(".storage"))
        if ensure_dir:
            storage_dir.mkdir(parents=True, exist_ok=True)
        for name in (
            "osservaprezzi_carburanti_cache.json",
            "osservaprezzi_carburanti_cache_metadata.json",
        ):
            (storage_dir / name).unlink(missing_ok=True)

    _cleanup(ensure_dir=True)
    yield
    _cleanup()
