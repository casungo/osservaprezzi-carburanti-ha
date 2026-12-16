"""Tests for privacy-safe diagnostics."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from platform import python_version
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.osservaprezzi_carburanti import diagnostics
from custom_components.osservaprezzi_carburanti.const import (
    CONF_CRON_EXPRESSION,
    CONF_STATION_ID,
    DOMAIN,
    HUB_UNIQUE_ID,
    SUBENTRY_TYPE_STATION,
)
from custom_components.osservaprezzi_carburanti.cron_helper import CronSimError


class _Coordinator:
    """Minimal coordinator accepted by diagnostics."""

    def __init__(self) -> None:
        self.data = {
            "station_info": {
                "name": "Private station",
                "address": "Private address",
                "latitude": 41.9,
                "longitude": 12.5,
            },
            "fuels": {"benzina_self": {"price": 1.8}},
            "services": [{"id": 1}],
            "opening_hours": [{"giornoSettimanaId": 1}],
        }
        self.last_update_success = True
        self.last_refresh_from_cache = False
        self.station_not_found = False
        self.station_id = "12345"
        self.csv_manager = SimpleNamespace(
            is_data_available=lambda _station_id: True,
            get_station_by_id=lambda _station_id: {"id": "12345"},
        )


@pytest.fixture(autouse=True)
def registry_status(monkeypatch):
    status = Mock(return_value={"initialized": True, "station_count": 100, "is_stale": False})
    monkeypatch.setattr(
        diagnostics, "get_shared_csv_manager", lambda hass: SimpleNamespace(registry_status=status)
    )
    return status


def _entry(coordinator) -> SimpleNamespace:
    return SimpleNamespace(
        runtime_data=SimpleNamespace(
            stations={"sub": SimpleNamespace(coordinator=coordinator, next_scheduled_refresh=None)}
        ),
        subentries={
            "sub": SimpleNamespace(
                subentry_type=SUBENTRY_TYPE_STATION,
                data={CONF_STATION_ID: "12345", CONF_CRON_EXPRESSION: "0 6 * * *"},
            ),
            "other": SimpleNamespace(subentry_type="other", data={}),
        },
        data={CONF_STATION_ID: "12345"},
        options={CONF_CRON_EXPRESSION: "0 6 * * *"},
    )


def test_diagnostics_redacts_station_and_omits_location() -> None:
    entry = _entry(_Coordinator())
    entry.data["address"] = "Private entry address"
    entry.options.update({CONF_STATION_ID: "54321", "longitude": 12.5})
    entry.subentries["sub"].data["latitude"] = 41.9
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(SimpleNamespace(), entry))

    manifest = Path(diagnostics.__file__).with_name("manifest.json")
    assert result["integration_version"] == json.loads(manifest.read_text())["version"]
    assert result["ha_version"] == "2026.3.0"
    assert result["python_version"] == python_version()
    station = result["stations"]["sub"]
    assert result["entry"]["data"][CONF_STATION_ID] == "**REDACTED**"
    assert "address" not in result["entry"]["data"]
    assert result["entry"]["options"][CONF_STATION_ID] == "**REDACTED**"
    assert "longitude" not in result["entry"]["options"]
    assert station["data"][CONF_STATION_ID] == "**REDACTED**"
    assert "latitude" not in station["data"]
    for private_value in ("12345", "54321", "Private", "41.9", "12.5", "station_info"):
        assert private_value not in str(result)


def test_diagnostics_flags_station_missing_from_registry() -> None:
    coordinator = _Coordinator()
    coordinator.csv_manager = SimpleNamespace(
        is_data_available=lambda _station_id: True,
        get_station_by_id=lambda _station_id: None,
    )
    result = asyncio.run(
        diagnostics.async_get_config_entry_diagnostics(SimpleNamespace(), _entry(coordinator))
    )
    assert result["stations"]["sub"]["coordinator"]["missing_from_registry"] is True

    absent_csv = _Coordinator()
    absent_csv.csv_manager = SimpleNamespace(
        is_data_available=lambda _station_id: False,
        get_station_by_id=lambda _station_id: None,
    )
    result = asyncio.run(
        diagnostics.async_get_config_entry_diagnostics(SimpleNamespace(), _entry(absent_csv))
    )
    assert result["stations"]["sub"]["coordinator"]["missing_from_registry"] is False


def test_diagnostics_reports_stale_fuels_and_invalid_schedule(monkeypatch) -> None:
    monkeypatch.setattr(
        diagnostics, "get_next_run_time", Mock(side_effect=CronSimError("invalid schedule"))
    )
    monkeypatch.setattr(
        diagnostics,
        "price_metadata",
        lambda **kwargs: {"price_is_stale": kwargs["last_update"] is not None},
    )
    coordinator = _Coordinator()
    coordinator.data["last_update"] = "2025-01-01T00:00:00+00:00"
    coordinator.data["fuels"] = {
        "benzina_self": {"price": 1.8, "last_update": "2020-01-01T00:00:00+00:00"},
        "gpl_self": {"price": 0.8},
        "gasolio_self": {"price": float("inf")},
    }
    result = asyncio.run(
        diagnostics.async_get_config_entry_diagnostics(SimpleNamespace(), _entry(coordinator))
    )
    details = result["stations"]["sub"]["coordinator"]
    assert details["stale_fuel_count"] == 1
    assert details["data_last_update"] == "2025-01-01T00:00:00+00:00"
    assert details["next_scheduled_refresh"] is None
    assert result["market_summary"]["valid_station_counts"]["gasolio"] == 0


def test_diagnostics_counts_selected_market_fuels_once_per_station():
    coordinator = _Coordinator()
    coordinator.data["fuels"].update(
        {
            "Blue_Diesel_self": {"price": 1.6},
            "Blue Diesel_servito": {"price": 1.7},
            "Bio ß_self": {"price": 2},
            "HVO_self": {"price": 1.5},
        }
    )
    entry = _entry(coordinator)
    entry.options["market_summary_fuels"] = [" Blue Diesel ", "Bio Ss", "GNL", "---", "   "]
    result = asyncio.run(
        diagnostics.async_get_config_entry_diagnostics(SimpleNamespace(data={}), entry)
    )
    assert result["market_summary"]["selected_fuels"] == ["Blue Diesel", "Bio Ss", "GNL"]
    assert result["market_summary"]["valid_station_counts"] == {
        "benzina": 1,
        "gasolio": 0,
        "gpl": 0,
        "metano": 0,
        "blue_diesel": 1,
        "bio_ss": 1,
        "gnl": 0,
    }


def test_hub_device_diagnostics(registry_status) -> None:
    hass = SimpleNamespace(data={})
    entry = _entry(_Coordinator())
    del entry.runtime_data
    device = SimpleNamespace(identifiers={(DOMAIN, HUB_UNIQUE_ID)})

    result = asyncio.run(diagnostics.async_get_device_diagnostics(hass, entry, device))

    registry_status.assert_called_once_with()
    assert result["loaded"] is False
    expected = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))
    expected.pop("stations")
    assert result == expected


@pytest.mark.parametrize("loaded", [True, False])
def test_station_device_diagnostics(loaded, registry_status) -> None:
    hass = SimpleNamespace(data={})
    entry = _entry(_Coordinator())
    entry.subentries["other"] = SimpleNamespace(data={CONF_STATION_ID: 67890})
    if loaded:
        other = _Coordinator()
        other.data = None
        entry.runtime_data.stations["other"] = SimpleNamespace(
            coordinator=other, next_scheduled_refresh=None
        )
    device = SimpleNamespace(identifiers={(DOMAIN, "67890")})

    result = asyncio.run(diagnostics.async_get_device_diagnostics(hass, entry, device))

    registry_status.assert_called_once_with()
    assert result["loaded"] is loaded
    assert result["registry"] == registry_status.return_value
    assert result["station"]["data"] == {CONF_STATION_ID: "**REDACTED**"}
    if loaded:
        assert result["station"]["coordinator"]["has_data"] is False
        assert result["station"]["coordinator"]["fuel_count"] == 0
    else:
        assert result["station"]["coordinator"] is None
    assert set(result) == {
        "loaded",
        "station",
        "registry",
        "integration_version",
        "ha_version",
        "python_version",
    }


def test_unknown_device_diagnostics(registry_status) -> None:
    entry = _entry(_Coordinator())
    device = SimpleNamespace(identifiers={("other_domain", "12345"), (DOMAIN, "unexpected")})

    result = asyncio.run(
        diagnostics.async_get_device_diagnostics(SimpleNamespace(data={}), entry, device)
    )

    assert result == {
        "loaded": False,
        "station": None,
        "integration_version": diagnostics._integration_version(),
        "ha_version": "2026.3.0",
        "python_version": python_version(),
    }
    registry_status.assert_not_called()
