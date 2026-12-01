"""Tests for privacy-safe diagnostics."""

from __future__ import annotations

import asyncio
from datetime import datetime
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


@pytest.fixture(autouse=True)
def registry_status(monkeypatch):
    status = Mock(return_value={"initialized": True, "station_count": 100, "is_stale": False})
    monkeypatch.setattr(
        diagnostics, "get_shared_csv_manager", lambda hass: SimpleNamespace(registry_status=status)
    )
    return status


def _entry(coordinator=None) -> SimpleNamespace:
    return SimpleNamespace(
        runtime_data=SimpleNamespace(stations={"sub": SimpleNamespace(coordinator=coordinator)})
        if coordinator is not None
        else None,
        subentries={
            "sub": SimpleNamespace(
                subentry_type=SUBENTRY_TYPE_STATION,
                data={CONF_STATION_ID: "12345", CONF_CRON_EXPRESSION: "0 6 * * *"},
            ),
            "other": SimpleNamespace(subentry_type="other", data={}),
        },
        entry_id="entry-1",
        data={CONF_STATION_ID: "12345"},
        options={CONF_CRON_EXPRESSION: "0 6 * * *"},
    )


def test_diagnostics_redacts_station_and_omits_location(monkeypatch, registry_status) -> None:
    monkeypatch.setattr(diagnostics, "get_next_run_time", lambda _: datetime(2025, 1, 1))
    coordinator = _Coordinator()
    hass = SimpleNamespace(data={DOMAIN: {"entry-1": {"coordinator": coordinator}}})

    entry = _entry(coordinator)
    entry.options[CONF_STATION_ID] = "12345"
    entry.data["address"] = "Private address"
    entry.subentries["sub"].data["latitude"] = 41.9
    entry.subentries["second"] = SimpleNamespace(
        subentry_type=SUBENTRY_TYPE_STATION, data={CONF_STATION_ID: "67890"}
    )
    entry.runtime_data.stations["second"] = SimpleNamespace(coordinator=coordinator)
    coordinator.data["fuels"]["benzina_servito"] = {"price": 1.9}
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))

    assert result["entry"]["data"][CONF_STATION_ID] == "**REDACTED**"
    assert result["loaded"] is True
    assert result["stations"]["sub"]["coordinator"] == {
        "last_update_success": True,
        "last_refresh_from_cache": False,
        "station_not_found": False,
        "data_last_update": None,
        "stale_fuel_count": 0,
        "next_scheduled_refresh": "2025-01-01T00:00:00",
        "has_data": True,
        "fuel_count": 2,
        "service_count": 1,
        "opening_hours_count": 1,
    }
    assert result["entry"]["options"][CONF_STATION_ID] == "**REDACTED**"
    assert result["stations"]["sub"]["data"][CONF_STATION_ID] == "**REDACTED**"
    assert all("registry" not in station for station in result["stations"].values())
    assert result["registry"]["station_count"] == 100
    registry_status.assert_called_once_with()
    assert result["station_count"] == 2
    assert result["market_summary"] == {
        "enabled": True,
        "selected_fuels": [],
        "service_mode": "any",
        "exclude_stale": False,
        "valid_station_counts": {"benzina": 2, "gasolio": 0, "gpl": 0, "metano": 0},
    }
    assert "12345" not in str(result)
    assert "67890" not in str(result)
    assert "station_info" not in result
    assert "latitude" not in str(result)
    assert "Private" not in str(result)


def test_diagnostics_handles_unloaded_entry() -> None:
    hass = SimpleNamespace(data={})

    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, _entry()))

    assert result == {
        "entry": {
            "data": {CONF_STATION_ID: "**REDACTED**"},
            "options": {CONF_CRON_EXPRESSION: "0 6 * * *"},
        },
        "loaded": False,
        "stations": {
            "sub": {
                "data": {
                    CONF_STATION_ID: "**REDACTED**",
                    CONF_CRON_EXPRESSION: "0 6 * * *",
                },
                "coordinator": None,
            },
        },
        "station_count": 1,
        "market_summary": {
            "enabled": True,
            "selected_fuels": [],
            "service_mode": "any",
            "exclude_stale": False,
            "valid_station_counts": {"benzina": 0, "gasolio": 0, "gpl": 0, "metano": 0},
        },
        "registry": {"initialized": True, "station_count": 100, "is_stale": False},
    }


def test_diagnostics_handles_unexpected_payload_shapes(monkeypatch) -> None:
    coordinator = _Coordinator()
    coordinator.data = {
        "fuels": [],
        "services": {},
        "opening_hours": {},
    }
    hass = SimpleNamespace(data={DOMAIN: {"entry-1": {"coordinator": coordinator}}})

    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, _entry(coordinator)))

    assert result["stations"]["sub"]["coordinator"]["fuel_count"] == 0
    assert result["stations"]["sub"]["coordinator"]["service_count"] == 0
    assert result["stations"]["sub"]["coordinator"]["opening_hours_count"] == 0


@pytest.mark.parametrize("error", [CronSimError, StopIteration, ValueError])
def test_diagnostics_reports_stale_fuels_and_invalid_schedule(monkeypatch, error) -> None:
    def invalid_schedule(_):
        raise error("invalid schedule")

    monkeypatch.setattr(diagnostics, "get_next_run_time", invalid_schedule)
    monkeypatch.setattr(
        diagnostics,
        "price_metadata",
        lambda **kwargs: {"price_is_stale": kwargs["last_update"] is not None},
    )
    coordinator = _Coordinator()
    coordinator.data["last_update"] = "2025-01-01T00:00:00+00:00"
    coordinator.data["fuels"] = {
        "old": {"last_update": "2020-01-01T00:00:00+00:00"},
        "invalid": None,
        42: {"price": 1.2},
        "benzina_unknown": {"price": 1.2},
        "gpl_self": {},
        "metano_servito": {"price": 0},
        "gasolio_self": {"price": float("inf")},
    }
    result = asyncio.run(
        diagnostics.async_get_config_entry_diagnostics(
            SimpleNamespace(data={DOMAIN: {"entry-1": {"coordinator": coordinator}}}),
            _entry(coordinator),
        )
    )
    assert result["stations"]["sub"]["coordinator"]["stale_fuel_count"] == 1
    assert (
        result["stations"]["sub"]["coordinator"]["data_last_update"] == "2025-01-01T00:00:00+00:00"
    )
    assert result["stations"]["sub"]["coordinator"]["next_scheduled_refresh"] is None

    assert result["market_summary"]["valid_station_counts"] == dict.fromkeys(
        ("benzina", "gasolio", "gpl", "metano"), 0
    )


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


@pytest.mark.parametrize("loaded", [True, False])
def test_hub_device_diagnostics(loaded, registry_status) -> None:
    hass = SimpleNamespace(data={})
    entry = _entry(_Coordinator() if loaded else None)
    if not loaded:
        del entry.runtime_data
    entry.options.update(
        market_summary_enabled=False,
        market_summary_fuels=["GPL"],
        market_summary_service_mode="served",
        market_summary_exclude_stale=False,
    )
    device = SimpleNamespace(identifiers={(DOMAIN, HUB_UNIQUE_ID)})

    result = asyncio.run(diagnostics.async_get_device_diagnostics(hass, entry, device))

    registry_status.assert_called_once_with()
    expected = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))
    expected.pop("stations")
    assert result == expected
    assert result["loaded"] is loaded
    assert result["market_summary"] == {
        "enabled": False,
        "selected_fuels": ["GPL"],
        "service_mode": "served",
        "exclude_stale": False,
        "valid_station_counts": {"benzina": int(loaded), "gasolio": 0, "gpl": 0, "metano": 0},
    }


@pytest.mark.parametrize("loaded", [True, False])
def test_station_device_diagnostics(loaded, registry_status) -> None:
    hass = SimpleNamespace(data={})
    entry = _entry(_Coordinator())
    entry.subentries["other"] = SimpleNamespace(data={CONF_STATION_ID: 67890})
    if loaded:
        other = _Coordinator()
        other.data = None
        entry.runtime_data.stations["other"] = SimpleNamespace(coordinator=other)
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
    assert set(result) == {"loaded", "station", "registry"}


@pytest.mark.parametrize("loaded", [True, False])
def test_unknown_device_diagnostics(loaded, registry_status) -> None:
    entry = _entry(_Coordinator() if loaded else None)
    device = SimpleNamespace(identifiers={("other_domain", "12345"), (DOMAIN, "unexpected")})

    result = asyncio.run(
        diagnostics.async_get_device_diagnostics(SimpleNamespace(data={}), entry, device)
    )

    assert result == {"loaded": False, "station": None}
    registry_status.assert_not_called()
