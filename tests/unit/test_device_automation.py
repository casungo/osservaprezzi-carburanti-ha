"""Unit coverage for device automation configuration and station lookup."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from custom_components.osservaprezzi_carburanti import device_condition, device_trigger, entity
from custom_components.osservaprezzi_carburanti.const import DOMAIN
from custom_components.osservaprezzi_carburanti.runtime import (
    OsservaprezziRuntimeData,
    StationRuntimeData,
)


@pytest.fixture
def hass(monkeypatch):
    devices = {
        "station": SimpleNamespace(identifiers={("other", "123"), (DOMAIN, "123")}),
        "market": SimpleNamespace(identifiers={(DOMAIN, "market_summary")}),
        "other": SimpleNamespace(identifiers={("other", "123")}),
    }
    monkeypatch.setattr(entity.dr, "async_get", lambda hass: SimpleNamespace(async_get=devices.get))
    return MagicMock()


@pytest.mark.parametrize("device_id", ["missing", "market", "other"])
def test_non_station_devices(hass, device_id):
    assert asyncio.run(device_trigger.async_get_triggers(hass, device_id)) == []
    assert asyncio.run(device_condition.async_get_conditions(hass, device_id)) == []


def test_cannot_attach_trigger_to_legacy_market_summary(hass):
    config = {"device_id": "market", "type": "price_changed"}
    with pytest.raises(device_trigger.InvalidDeviceAutomationConfig, match="Station device"):
        asyncio.run(device_trigger.async_attach_trigger(hass, config, Mock(), {}))


@pytest.mark.parametrize("condition_type", ["is_open", "is_closed"])
def test_condition_uses_current_loaded_station(hass, monkeypatch, condition_type):
    coordinator = SimpleNamespace(
        data=None,
        config_entry=SimpleNamespace(options={}),
        subentry=SimpleNamespace(data={}),
    )
    other_station = StationRuntimeData("other-subentry", "456", SimpleNamespace(data=None))
    station = StationRuntimeData("station-subentry", "123", coordinator)
    runtime = OsservaprezziRuntimeData({other_station.subentry_id: other_station})
    hass.config_entries.async_loaded_entries.return_value = [
        SimpleNamespace(),
        SimpleNamespace(runtime_data=runtime),
    ]
    check = device_condition.async_condition_from_config(
        hass, {"device_id": "station", "type": condition_type}
    )
    assert check(hass, None) is False
    runtime.stations[station.subentry_id] = station
    assert check(hass, None) is False
    coordinator.data = {"opening_hours": []}
    assert check(hass, None) is False

    coordinator.data = {"opening_hours": [{"giornoSettimanaId": 1, "flagH24": True}]}
    monkeypatch.setattr(
        device_condition.dt_util, "now", lambda: datetime(2026, 11, 30, 12, tzinfo=UTC)
    )
    assert check(hass, None) is (condition_type == "is_open")
    monkeypatch.setattr(
        device_condition.dt_util, "now", lambda: datetime(2026, 12, 1, 12, tzinfo=UTC)
    )
    assert check(hass, None) is (condition_type == "is_closed")

    hass.config_entries.async_loaded_entries.return_value = []
    assert check(hass, None) is False


def test_price_stale_condition_filters_to_tracked_fuels(hass, monkeypatch):
    from custom_components.osservaprezzi_carburanti import price_metadata as pm

    now = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(device_condition.dt_util, "now", lambda: now)
    monkeypatch.setattr(pm.dt_util, "parse_datetime", datetime.fromisoformat)
    coordinator = SimpleNamespace(
        data={
            "fuels": {
                "Benzina_self": {"price": 1.80, "last_update": "2026-06-10T10:00:00+00:00"},
                "Gasolio_servito": {"price": 1.90, "last_update": "2026-05-01T10:00:00+00:00"},
            }
        },
        config_entry=SimpleNamespace(
            options={"tracked_fuels": ["Benzina"], "tracked_service_modes": ["self"]}
        ),
        subentry=SimpleNamespace(data={}),
    )
    assert device_condition._has_prices(coordinator, "is_price_stale") is False
    assert device_condition._has_prices(coordinator, "has_fresh_prices") is True
