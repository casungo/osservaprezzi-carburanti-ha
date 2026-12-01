"""Unit coverage for device automation configuration and station lookup."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from custom_components.osservaprezzi_carburanti import device_condition, device_trigger, entity
from custom_components.osservaprezzi_carburanti.const import (
    DOMAIN,
    EVENT_PRICE_CHANGED,
    HUB_UNIQUE_ID,
    PriceDirection,
)
from custom_components.osservaprezzi_carburanti.runtime import (
    OsservaprezziRuntimeData,
    StationRuntimeData,
)


@pytest.fixture
def hass(monkeypatch):
    devices = {
        "station": SimpleNamespace(identifiers={("other", "123"), (DOMAIN, "123")}),
        "hub": SimpleNamespace(identifiers={(DOMAIN, HUB_UNIQUE_ID)}),
        "market": SimpleNamespace(identifiers={(DOMAIN, "market_summary")}),
        "other": SimpleNamespace(identifiers={("other", "123")}),
    }
    monkeypatch.setattr(entity.dr, "async_get", lambda hass: SimpleNamespace(async_get=devices.get))
    return MagicMock()


@pytest.mark.parametrize("device_id", ["missing", "hub", "market", "other"])
def test_non_station_devices(hass, device_id):
    assert asyncio.run(device_trigger.async_get_triggers(hass, device_id)) == []
    assert asyncio.run(device_condition.async_get_conditions(hass, device_id)) == []
    config = {"device_id": device_id, "type": "is_closed"}
    assert device_condition.async_condition_from_config(hass, config)(hass, None) is False
    with pytest.raises(device_trigger.InvalidDeviceAutomationConfig, match="Station device"):
        asyncio.run(device_trigger.async_attach_trigger(hass, config, Mock(), {}))


def test_station_automation_discovery(hass):
    common = {"domain": DOMAIN, "device_id": "station"}
    assert asyncio.run(device_trigger.async_get_triggers(hass, "station")) == [
        {**common, "platform": "device", "type": kind}
        for kind in ("price_changed", "price_decreased", "price_increased")
    ]
    assert asyncio.run(device_condition.async_get_conditions(hass, "station")) == [
        {**common, "condition": "device", "type": kind} for kind in ("is_open", "is_closed")
    ]


@pytest.mark.parametrize(
    ("trigger_type", "event_data"),
    [
        ("price_changed", {"station_id": "123"}),
        ("price_decreased", {"station_id": "123", "direction": PriceDirection.DOWN}),
        ("price_increased", {"station_id": "123", "direction": PriceDirection.UP}),
    ],
)
def test_attach_trigger(hass, monkeypatch, trigger_type, event_data):
    schema = Mock()
    unsubscribe = Mock()
    attach = AsyncMock(return_value=unsubscribe)
    monkeypatch.setattr(
        device_trigger,
        "event_trigger",
        SimpleNamespace(TRIGGER_SCHEMA=schema, async_attach_trigger=attach),
    )
    action, info = Mock(), {"trigger_data": {"id": "price"}}
    config = {"device_id": "station", "type": trigger_type}
    assert (
        asyncio.run(device_trigger.async_attach_trigger(hass, config, action, info)) is unsubscribe
    )
    schema.assert_called_once_with(
        {"platform": "event", "event_type": EVENT_PRICE_CHANGED, "event_data": event_data}
    )
    attach.assert_awaited_once_with(hass, schema.return_value, action, info, platform_type="device")


@pytest.mark.parametrize("condition_type", ["is_open", "is_closed"])
def test_condition_uses_current_loaded_station(hass, monkeypatch, condition_type):
    coordinator = SimpleNamespace(data=None)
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
    hass.config_entries.async_loaded_entries.assert_called_once_with(DOMAIN)
    runtime.stations[station.subentry_id] = station
    assert check(hass, None) is False
    coordinator.data = {"opening_hours": []}
    assert check(hass, None) is False

    coordinator.data = {"opening_hours": [{"giornoSettimanaId": 1, "flagH24": True}]}
    monkeypatch.setattr(device_condition.dt_util, "now", lambda: datetime(2026, 11, 30, 12))
    assert check(hass, None) is (condition_type == "is_open")
    monkeypatch.setattr(device_condition.dt_util, "now", lambda: datetime(2026, 12, 1, 12))
    assert check(hass, None) is (condition_type == "is_closed")

    hass.config_entries.async_loaded_entries.return_value = []
    assert check(hass, None) is False
