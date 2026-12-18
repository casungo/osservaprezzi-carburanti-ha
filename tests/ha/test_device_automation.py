"""Exercise station device automations through Home Assistant."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol

from homeassistant.components.device_automation import (
    DeviceAutomationType,
    _async_get_device_automation_capabilities,
    async_get_device_automations,
)
from homeassistant.components.device_automation.action import async_call_action_from_config
from homeassistant.core import Context
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.osservaprezzi_carburanti import device_condition
from custom_components.osservaprezzi_carburanti.const import (
    DOMAIN,
    EVENT_PRICE_CHANGED,
    HUB_UNIQUE_ID,
    PriceDirection,
)
from custom_components.osservaprezzi_carburanti.csv_manager import CSVStationManager
from custom_components.osservaprezzi_carburanti.device_trigger import TRIGGER_SCHEMA
from tests.ha.test_hub import hub
from tests.ha.test_init import _station_payload


@pytest.mark.parametrize(
    ("schema", "key"),
    [(TRIGGER_SCHEMA, "platform"), (device_condition.CONDITION_SCHEMA, "condition")],
)
@pytest.mark.parametrize("extra", [{}, {"type": "unknown"}])
def test_device_automation_schema_requires_known_type(schema, key, extra):
    with pytest.raises(vol.Invalid, match="type"):
        schema({key: "device", "device_id": "station", "domain": DOMAIN, **extra})


async def test_station_device_automations(hass, monkeypatch):
    station_id = "123"
    monday = datetime(2026, 11, 30, 12, tzinfo=UTC)
    monkeypatch.setattr(device_condition, "dt_util", SimpleNamespace(now=lambda: monday))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=_station_payload(station_id)),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = hub(station_id)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    station_device = next(
        device for device in devices if (DOMAIN, station_id) in device.identifiers
    )
    hub_device = next(device for device in devices if (DOMAIN, HUB_UNIQUE_ID) in device.identifiers)
    device_ids = [station_device.id, hub_device.id]
    triggers = await async_get_device_automations(hass, DeviceAutomationType.TRIGGER, device_ids)
    conditions = await async_get_device_automations(
        hass, DeviceAutomationType.CONDITION, device_ids
    )
    triggers_by_type = {
        item["type"]: item for item in triggers[station_device.id] if item["domain"] == DOMAIN
    }
    conditions_by_type = {
        item["type"]: item for item in conditions[station_device.id] if item["domain"] == DOMAIN
    }
    price_triggers = {"price_changed", "price_decreased", "price_increased"}
    opening_triggers = {"station_opened", "station_closed"}
    assert set(triggers_by_type) == price_triggers | opening_triggers | {"reached_30d_low"}
    opening_conditions = {"is_open", "is_closed"}
    assert set(conditions_by_type) == opening_conditions | {
        "is_price_stale",
        "has_fresh_prices",
        "has_service",
    }
    assert all(item["domain"] != DOMAIN for item in triggers[hub_device.id])
    assert all(item["domain"] != DOMAIN for item in conditions[hub_device.id])
    actions = await async_get_device_automations(hass, DeviceAutomationType.ACTION, device_ids)
    (refresh,) = [item for item in actions[station_device.id] if item["domain"] == DOMAIN]
    assert refresh["type"] == "refresh_prices"
    assert all(item["domain"] != DOMAIN for item in actions[hub_device.id])
    context = Context()
    station = next(iter(entry.runtime_data.stations.values()))
    refresh_request = AsyncMock()
    monkeypatch.setattr(station.coordinator, "async_request_manual_refresh", refresh_request)
    await async_call_action_from_config(hass, refresh, {}, context)
    refresh_request.assert_awaited_once()

    trigger_fields = await _async_get_device_automation_capabilities(
        hass, DeviceAutomationType.TRIGGER, triggers_by_type["reached_30d_low"]
    )
    assert [field["name"] for field in trigger_fields["extra_fields"]] == ["fuel", "service_mode"]
    assert trigger_fields["extra_fields"][0]["selector"]["select"]["custom_value"] is True
    service_fields = await _async_get_device_automation_capabilities(
        hass, DeviceAutomationType.CONDITION, conditions_by_type["has_service"]
    )
    (service_field,) = service_fields["extra_fields"]
    assert service_field["required"] is True
    assert "ev_charging" in service_field["selector"]["select"]["options"]

    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": f"{trigger_type}_{condition_type}",
                    "alias": f"{trigger_type} {condition_type}",
                    "trigger": triggers_by_type[trigger_type],
                    "condition": conditions_by_type[condition_type],
                    "action": {
                        "event": "station_automation_test",
                        "event_data": {
                            "trigger_type": trigger_type,
                            "condition_type": condition_type,
                        },
                        "event_data_template": {"price": "{{ trigger.event.data.new_price }}"},
                    },
                }
                for trigger_type in sorted(price_triggers)
                for condition_type in sorted(opening_conditions)
            ]
            + [
                {
                    "id": trigger_type,
                    "triggers": [triggers_by_type[trigger_type]],
                    "actions": [{"event": trigger_type}],
                }
                for trigger_type in sorted(opening_triggers)
            ]
            + [
                {
                    "id": "reached_30d_low",
                    "triggers": [
                        {
                            **triggers_by_type["reached_30d_low"],
                            "fuel": "benzina",
                            "service_mode": "self",
                        }
                    ],
                    "conditions": [
                        {**conditions_by_type["has_service"], "service": "food_beverage"}
                    ],
                    "actions": [{"event": "reached_30d_low"}],
                }
            ]
        },
    )
    await hass.async_block_till_done()
    events = []
    hass.bus.async_listen("station_automation_test", events.append)

    async def fire_price(changed_station, direction, price):
        hass.bus.async_fire(
            EVENT_PRICE_CHANGED,
            {"station_id": changed_station, "direction": direction, "new_price": price},
        )
        await hass.async_block_till_done()
        result = {
            (event.data["trigger_type"], event.data["condition_type"], event.data["price"])
            for event in events
        }
        events.clear()
        return result

    assert await fire_price("456", PriceDirection.DOWN, 1.6) == set()
    assert await fire_price(station_id, PriceDirection.DOWN, 1.6) == {
        ("price_changed", "is_open", 1.6),
        ("price_decreased", "is_open", 1.6),
    }
    data = station.coordinator.data
    assert data is not None
    data["opening_hours"] = [
        {"giornoSettimanaId": day, "flagH24": True, "flagChiusura": True} for day in range(1, 9)
    ]
    assert await fire_price(station_id, PriceDirection.UP, 1.8) == set()

    # Keep a valid weekly schedule while explicitly closing today's schedule.
    data["opening_hours"][1]["flagChiusura"] = False
    assert await fire_price(station_id, PriceDirection.UP, 1.8) == {
        ("price_changed", "is_closed", 1.8),
        ("price_increased", "is_closed", 1.8),
    }

    automation_events = []
    for event_type in (*opening_triggers, "reached_30d_low"):
        hass.bus.async_listen(event_type, automation_events.append)

    for changed in (
        {"fuel_name": "Gasolio"},
        {"service_mode": "served"},
        {"is_30d_low": False},
        {},
    ):
        hass.bus.async_fire(
            EVENT_PRICE_CHANGED,
            {
                "station_id": station_id,
                "direction": "down",
                "fuel_name": "Benzina",
                "new_price": 1.65,
                "service_mode": "self",
                "is_30d_low": True,
                **changed,
            },
        )
        await hass.async_block_till_done()
    assert [event.event_type for event in automation_events] == ["reached_30d_low"]

    closed = deepcopy(data)
    other_day = dt_util.now().isoweekday() % 7 + 1
    for day in closed["opening_hours"]:
        day["flagChiusura"] = day["giornoSettimanaId"] != other_day
    station.coordinator.async_set_updated_data(closed)
    await hass.async_block_till_done()
    reopened = deepcopy(data)
    for day in reopened["opening_hours"]:
        day["flagChiusura"] = False
    station.coordinator.async_set_updated_data(reopened)
    await hass.async_block_till_done()
    assert [event.event_type for event in automation_events] == [
        "reached_30d_low",
        "station_closed",
        "station_opened",
    ]

    # Non-service condition capabilities return an empty dict.
    assert (
        await device_condition.async_get_condition_capabilities(hass, conditions_by_type["is_open"])
        == {}
    )

    # Price freshness conditions evaluate against the station's stale threshold.
    is_stale = device_condition.async_condition_from_config(
        hass, conditions_by_type["is_price_stale"]
    )
    has_fresh = device_condition.async_condition_from_config(
        hass, conditions_by_type["has_fresh_prices"]
    )
    # _station_payload has an old 2025 insertDate relative to monday (2026-11-30).
    assert is_stale(hass) is True
    assert has_fresh(hass) is False

    fresh_data = deepcopy(station.coordinator.data)
    assert fresh_data is not None
    for fuel in fresh_data["fuels"].values():
        fuel["last_update"] = "2026-11-30T10:00:00+00:00"
    station.coordinator.async_set_updated_data(fresh_data)
    assert is_stale(hass) is False
    assert has_fresh(hass) is True

    # Unknown device returns False for conditions and raises for actions.
    unknown_check = device_condition.async_condition_from_config(
        hass,
        {"condition": "device", "domain": DOMAIN, "device_id": "missing-device", "type": "is_open"},
    )
    assert unknown_check(hass) is False
    assert device_condition._has_prices(SimpleNamespace(data=None), "has_fresh_prices") is False

    from homeassistant.components.device_automation.exceptions import InvalidDeviceAutomationConfig

    with pytest.raises(InvalidDeviceAutomationConfig):
        await async_call_action_from_config(
            hass,
            {"device_id": "missing-device", "domain": DOMAIN, "type": "refresh_prices"},
            {},
            context,
        )
