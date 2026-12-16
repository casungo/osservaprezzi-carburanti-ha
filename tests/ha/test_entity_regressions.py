"""Real Home Assistant regressions for station entity metadata."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from freezegun import freeze_time
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components.binary_sensor import DATA_COMPONENT as BINARY_SENSOR_COMPONENT
from homeassistant.components.recorder.db_schema import StateAttributes
from homeassistant.components.sensor import DATA_COMPONENT
from homeassistant.const import EVENT_STATE_CHANGED, EntityCategory
from homeassistant.core import Event, is_callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.icon import async_get_icons
from homeassistant.helpers.translation import async_translate_state_attr
from homeassistant.util import dt as dt_util

from custom_components.osservaprezzi_carburanti import entity as entity_module
from custom_components.osservaprezzi_carburanti.const import (
    CONF_STATION_ID,
    DOMAIN,
    EVENT_PRICE_CHANGED,
    SERVICE_COMPARE_STATIONS,
)
from custom_components.osservaprezzi_carburanti.csv_manager import CSVStationManager
from tests.ha.test_init import STATION_ID, _station_payload


@pytest.mark.parametrize(
    ("language", "served_name", "always_open_name", "direction_names"),
    [
        ("en", "Served", "Open 24/7", ("Increasing", "Decreasing", "Unchanged", "New")),
        ("it", "Servito", "Aperta 24/7", ("In aumento", "In calo", "Invariato", "Nuovo")),
    ],
)
async def test_entities_keep_translation_keys_and_device_configuration_url(
    hass, monkeypatch, language, served_name, always_open_name, direction_names
) -> None:
    """Expose localized names without changing stable entity or device identity."""
    hass.config.language = language
    await hass.config.async_set_time_zone("Europe/Rome")
    payload = _station_payload()
    fuel_icons = {
        "Benzina": ("petrol", "mdi:gas-station"),
        "HVO": ("diesel", "mdi:fuel"),
        "GPL": ("lpg", "mdi:gas-cylinder"),
        "GNL": ("methane", "mdi:molecule-co2"),
        "LNG": ("methane", "mdi:molecule-co2"),
        "CNG": ("methane", "mdi:molecule-co2"),
        "Biometano": ("methane", "mdi:molecule-co2"),
        "L-GNC": ("methane", "mdi:molecule-co2"),
        "Other": ("other", "mdi:currency-eur"),
    }
    served_icons = {
        "petrol": "mdi:gas-station-outline",
        "diesel": "mdi:truck",
        "lpg": "mdi:propane-tank-outline",
        "methane": "mdi:molecule",
        "other": "mdi:cash",
    }
    payload["brand"] = "PompeBianche"
    hass.config.latitude = 41.8759
    hass.config.longitude = 12.4633
    petrol = payload["fuels"][0]
    payload["fuels"] = [
        {**petrol, "name": fuel, "fuelId": fuel_id, "isSelf": is_self}
        for fuel_id, fuel in enumerate(fuel_icons, start=1)
        for is_self in (True, False)
    ]
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=payload),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(
        CSVStationManager,
        "get_station_by_id",
        lambda self, station_id: {"id": station_id, "latitude": 41.8759, "longitude": 12.4633},
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Station",
        unique_id=STATION_ID,
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    obsolete_name = entity_registry.async_get_or_create(
        "sensor", DOMAIN, f"{STATION_ID}_name", config_entry=entry
    )
    service = entity_registry.async_get_or_create(
        "binary_sensor", DOMAIN, f"{STATION_ID}_service_1", config_entry=entry
    )
    existing_self_price = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{STATION_ID}_Benzina_self",
        config_entry=entry,
        suggested_object_id="station_benzina_self",
        translation_key="fuel_price_self",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entity_registry.async_get(obsolete_name.entity_id) is None
    assert entity_registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_name") is None
    for platform, unique_id, translation_key in (
        ("sensor", f"{STATION_ID}_company", "station_company"),
        ("sensor", f"{STATION_ID}_location", "location"),
        ("sensor", f"{STATION_ID}_next_change", "next_change"),
        ("binary_sensor", f"{STATION_ID}_open_closed", "station_open_closed"),
        ("binary_sensor", f"{STATION_ID}_service_1", "food_beverage"),
    ):
        entity_id = entity_registry.async_get_entity_id(platform, DOMAIN, unique_id)
        assert entity_id is not None
        assert entity_registry.async_get(entity_id).translation_key == translation_key

    company_id = entity_registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_company")
    assert company_id is not None
    company = entity_registry.async_get(company_id)
    assert company is not None
    assert company.entity_category == EntityCategory.DIAGNOSTIC
    assert company.disabled_by == er.RegistryEntryDisabler.INTEGRATION

    for fuel_suffix, translation_key, expected_name, expected_id in (
        ("self", "fuel_price_petrol_self", "Self", existing_self_price.entity_id),
        (
            "servito",
            "fuel_price_petrol_served",
            served_name,
            f"sensor.union_borghesano_lucchese_benzina_{served_name.lower()}",
        ),
    ):
        entity_id = entity_registry.async_get_entity_id(
            "sensor", DOMAIN, f"{STATION_ID}_Benzina_{fuel_suffix}"
        )
        assert entity_id == expected_id
        registered = entity_registry.async_get(entity_id)
        assert registered.translation_key == translation_key
        assert registered.original_name == f"Benzina {expected_name}"
        assert hass.states.get(entity_id).name == f"{payload['name']} Benzina {expected_name}"

    icons = await async_get_icons(hass, "entity", [DOMAIN])
    for fuel, (category, icon) in fuel_icons.items():
        for suffix, mode in (("self", "self"), ("servito", "served")):
            entity_id = entity_registry.async_get_entity_id(
                "sensor", DOMAIN, f"{STATION_ID}_{fuel}_{suffix}"
            )
            assert entity_id is not None
            key = f"fuel_price_{category}_{mode}"
            assert entity_registry.async_get(entity_id).translation_key == key
            icon_config = icons[DOMAIN]["sensor"][key]
            assert icon_config["default"] == (icon if mode == "self" else served_icons[category])
            assert set(icon_config["state_attributes"]["price_direction"]["state"]) == {
                "up",
                "down",
                "unchanged",
                "new",
            }
            attributes = hass.states.get(entity_id).attributes
            assert "icon" not in attributes
            assert attributes["service_mode"] == mode
            assert "is_self_service" not in attributes
            for direction, expected in zip(
                ("up", "down", "unchanged", "new"), direction_names, strict=True
            ):
                assert (
                    async_translate_state_attr(
                        hass, direction, "sensor", DOMAIN, key, None, "price_direction"
                    )
                    == expected
                )
            for value, expected in (("self", "Self"), ("served", served_name)):
                assert (
                    async_translate_state_attr(
                        hass, value, "sensor", DOMAIN, key, None, "service_mode"
                    )
                    == expected
                )

    for platform, key in (("sensor", "market_cheapest"), ("event", "price_changed")):
        for mode, expected in (("self", "Self"), ("served", served_name)):
            assert (
                async_translate_state_attr(hass, mode, platform, DOMAIN, key, None, "service_mode")
                == expected
            )

    open_id = entity_registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{STATION_ID}_open_closed"
    )
    open_state = hass.states.get(open_id)
    assert open_state.attributes["today_schedule"] == "24/7"
    assert len(open_state.attributes["weekly_schedule"]) == 8
    location_id = entity_registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_location")
    location = hass.states.get(location_id)
    assert location.attributes["distance_from_home_km"] == 0
    assert "food_beverage" in location.attributes["available_services"]
    assert location.attributes["osservaprezzi_url"].endswith(f"/dettaglio/{STATION_ID}")
    status = open_state.attributes["today_schedule_status"]
    assert status == "always_open"
    assert (
        async_translate_state_attr(
            hass,
            status,
            "binary_sensor",
            DOMAIN,
            "station_open_closed",
            None,
            "today_schedule_status",
        )
        == always_open_name
    )

    service_state = hass.states.get(service.entity_id)
    assert service_state.state == "on"
    assert {"service_id", "service_name", "service_icon"}.isdisjoint(service_state.attributes)

    for platform, suffix, visible_attributes, recorded_attributes in (
        (
            "sensor",
            "location",
            {
                "latitude",
                "longitude",
                "distance_from_home_km",
                "available_services",
                "osservaprezzi_url",
            },
            set(),
        ),
        (
            "binary_sensor",
            "open_closed",
            {
                "today_schedule",
                "today_schedule_status",
                "weekly_schedule",
                "is_holiday_today",
                "self_service_h24",
            },
            set(),
        ),
        (
            "sensor",
            "Benzina_self",
            {
                "station_name",
                "station_address",
                "station_brand",
                "last_update",
                "price_is_stale",
                "validity_date",
                "previous_price",
                "price_changed_at",
                "price_delta",
                "price_delta_pct",
                "history_days",
                "is_30d_low",
                "is_30d_high",
                "avg_7d",
                "vs_avg_7d_pct",
                "price_direction",
                "service_mode",
            },
            {"last_update", "price_is_stale"},
        ),
    ):
        entity_id = entity_registry.async_get_entity_id(platform, DOMAIN, f"{STATION_ID}_{suffix}")
        state = hass.states.get(entity_id)
        assert visible_attributes <= state.attributes.keys()
        assert "price_age_minutes" not in state.attributes
        event = Event(EVENT_STATE_CHANGED, {"new_state": state})
        stored = json.loads(StateAttributes.shared_attrs_bytes_from_event(event, None))
        assert stored.keys() & visible_attributes == recorded_attributes

    device_registry = dr.async_get(hass)
    device = device_registry.async_get_device_by_identifier((DOMAIN, STATION_ID), entry.entry_id)
    assert device is not None
    assert device.serial_number == STATION_ID
    assert device.manufacturer == "Pompe Bianche"
    assert device.configuration_url == (
        f"https://carburanti.mise.gov.it/ospzSearch/dettaglio/{STATION_ID}"
    )

    next_id = entity_registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_next_change")
    next_entity = hass.data[DATA_COMPONENT].get_entity(next_id)
    assert is_callback(next_entity._handle_time_tick)
    assert next_entity._time_listener is None
    previous_tick = next_entity._next_change_now
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=1))
    await hass.async_block_till_done()
    assert next_entity._next_change_now == previous_tick

    coordinator = next(iter(entry.runtime_data.stations.values())).coordinator
    coordinator.async_set_updated_data(
        {
            **coordinator.data,
            "opening_hours": [
                {
                    "giornoSettimanaId": day,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "08:00",
                    "oraChiusuraOrarioContinuato": "20:00",
                }
                for day in range(1, 8)
            ],
        }
    )
    attributes = hass.states.get(open_id).attributes
    assert attributes["today_schedule"] == "08:00-20:00"
    assert attributes["today_schedule_status"] == "scheduled"
    assert next_entity._time_listener is not None
    _, transition_time = next_entity._next_change
    assert transition_time is not None
    assert next_entity.native_value == dt_util.as_utc(transition_time)
    assert next_entity.native_value.tzinfo is not None
    attributes = hass.states.get(next_id).attributes
    assert attributes["device_class"] == "timestamp"
    assert attributes["change_type"] in {"opens_at", "closes_at"}
    assert {"next_change_time", "minutes_until_change"}.isdisjoint(attributes)
    async_fire_time_changed(hass, dt_util.as_utc(transition_time))
    await hass.async_block_till_done()
    assert next_entity._next_change_now >= transition_time
    assert next_entity._next_change_now.tzinfo == dt_util.get_default_time_zone()

    coordinator.async_set_updated_data({**coordinator.data, "opening_hours": []})
    assert hass.states.get(next_id).state == "unavailable"

    assert await hass.config_entries.async_unload(entry.entry_id)


@freeze_time("2026-03-28 22:59:59+00:00", real_asyncio=True)
async def test_open_closed_refreshes_schedule_at_local_midnight(hass, monkeypatch) -> None:
    """Publish Sunday's closure while the station stays off across midnight."""
    await hass.config.async_set_time_zone("Europe/Rome")
    timezone = dt_util.get_default_time_zone()
    midnight = datetime(2026, 3, 29, tzinfo=timezone)
    payload = _station_payload()
    payload["orariapertura"] = [
        {
            "giornoSettimanaId": day,
            "flagOrarioContinuato": True,
            "oraAperturaOrarioContinuato": "07:00",
            "oraChiusuraOrarioContinuato": "19:00",
        }
        for day in (1, 6)
    ] + [{"giornoSettimanaId": 7, "flagChiusura": True}]
    fetch = AsyncMock(return_value=payload)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data", fetch
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(
        CSVStationManager,
        "get_station_by_id",
        lambda self, station_id: {"id": station_id, "latitude": 41.8759, "longitude": 12.4633},
    )
    track_point = Mock(wraps=entity_module.async_track_point_in_utc_time)
    monkeypatch.setattr(entity_module, "async_track_point_in_utc_time", track_point)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Station",
        unique_id=STATION_ID,
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    open_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{STATION_ID}_open_closed"
    )
    assert open_id is not None
    open_entity = hass.data[BINARY_SENSOR_COMPONENT].get_entity(open_id)
    state = hass.states.get(open_id)
    assert state.state == "off"
    assert state.attributes["today_schedule"] == "07:00-19:00"
    assert state.attributes["today_schedule_status"] == "scheduled"
    assert [
        call.args[2]
        for call in track_point.call_args_list
        if call.args[1] == open_entity._handle_time_tick
    ] == [dt_util.as_utc(midnight)]
    track_point.reset_mock()
    fetch_count = fetch.await_count

    with freeze_time(midnight, real_asyncio=True):
        # The loop's monotonic clock did not advance when the wall clock moved.
        async_fire_time_changed(hass, midnight + timedelta(seconds=1))
        await hass.async_block_till_done()

    state = hass.states.get(open_id)
    assert state.state == "off"
    assert state.attributes["today_schedule"] is None
    assert state.attributes["today_schedule_status"] == "closed"
    assert fetch.await_count == fetch_count
    assert [
        call.args[2]
        for call in track_point.call_args_list
        if call.args[1] == open_entity._handle_time_tick
    ] == [dt_util.as_utc(midnight + timedelta(days=1))]

    coordinator = open_entity.coordinator
    coordinator.async_set_updated_data({**coordinator.data, "opening_hours": []})
    assert hass.states.get(open_id).state == "unavailable"
    assert open_entity._time_listener is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_price_units_in_entities_comparison_and_events(hass, monkeypatch) -> None:
    """Publish the fuel's price unit through Home Assistant."""
    units = {
        "Metano": "€/kg",
        "GNL": "€/kg",
        "LNG": "€/kg",
        "CNG": "€/kg",
        "L-GNC": "€/kg",
        "Biometano": "€/kg",
        "Bio-Metano": "€/kg",
        "Benzina": "€/L",
        "Gasolio": "€/L",
        "GPL": "€/L",
    }
    payload = _station_payload()
    payload["fuels"] = [
        {**payload["fuels"][0], "name": fuel, "fuelId": fuel_id}
        for fuel_id, fuel in enumerate(units, start=1)
    ]
    fetch = AsyncMock(return_value=payload)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data", fetch
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: None)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Station",
        unique_id=STATION_ID,
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    expected_units = {f"{fuel}_self": unit for fuel, unit in units.items()}
    for fuel_key, unit in expected_units.items():
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_{fuel_key}")
        assert hass.states.get(entity_id).attributes["unit_of_measurement"] == unit
    for fuel in ("Benzina", "Gasolio", "GPL", "Metano"):
        for kind in ("cheapest", "average"):
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"market_{kind}_{fuel.lower()}"
            )
            assert hass.states.get(entity_id).attributes["unit_of_measurement"] == units[fuel]

    response = await hass.services.async_call(
        DOMAIN, SERVICE_COMPARE_STATIONS, {}, blocking=True, return_response=True
    )
    station = next(iter(response["stations"].values()))
    assert {key: row["unit"] for key, row in station["fuels"].items()} == expected_units
    assert {row["fuel_key"]: row["unit"] for row in response["ranking"]} == expected_units
    for row in [*station["fuels"].values(), *response["ranking"]]:
        assert row["service_mode"] == "self"
        assert "is_self" not in row

    events = []
    hass.bus.async_listen(EVENT_PRICE_CHANGED, events.append)
    fetch.return_value = {
        **payload,
        "fuels": [{**fuel, "price": 1.6} for fuel in payload["fuels"]],
    }
    coordinator = next(iter(entry.runtime_data.stations.values())).coordinator
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert {event.data["fuel_key"]: event.data["unit"] for event in events} == expected_units
    assert {event.data["subentry_id"] for event in events} == {coordinator.subentry.subentry_id}
    assert {event.data["service_mode"] for event in events} == {"self"}
    assert {event.data["delta"] for event in events} == {
        round(1.6 - payload["fuels"][0]["price"], 3)
    }

    assert await hass.config_entries.async_unload(entry.entry_id)
