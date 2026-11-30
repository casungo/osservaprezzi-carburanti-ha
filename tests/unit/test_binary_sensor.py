"""Tests for binary sensor entities."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from homeassistant.const import MATCH_ALL, EntityCategory

from custom_components.osservaprezzi_carburanti import binary_sensor as binary_sensor_module
from custom_components.osservaprezzi_carburanti.binary_sensor import (
    SERVICE_BINARY_SENSOR_DESCRIPTIONS,
    StationOpenClosedBinarySensor,
    StationServiceBinarySensor,
    async_setup_entry,
)
from custom_components.osservaprezzi_carburanti.const import CONF_STATION_ID, DOMAIN


def _sample_station_data():
    return {
        "station_info": {
            "id": "12345",
            "name": "Station Alpha",
            "nomeImpianto": "Alpha Fuel",
            "brand": "Brand X",
            "address": "Via Roma 1",
            "station_type": "Stradale",
        },
        "opening_hours": [
            {
                "giornoSettimanaId": 1,
                "flagOrarioContinuato": True,
                "oraAperturaOrarioContinuato": "08:00",
                "oraChiusuraOrarioContinuato": "20:00",
            }
        ],
        "services": [{"id": 1}, "8"],
    }


class TestBinarySensorSetup:
    def test_setup_entry_creates_binary_entities_and_unique_ids(self):
        listeners = []
        coordinator = SimpleNamespace(
            data=_sample_station_data(),
            hass=SimpleNamespace(),
            async_add_listener=lambda listener: listeners.append(listener) or listeners.pop,
        )
        entry = SimpleNamespace(
            entry_id="entry_1",
            data={CONF_STATION_ID: "12345"},
            async_on_unload=lambda unsubscribe: None,
        )
        coordinator.subentry = entry
        coordinator.station_id = entry.data[CONF_STATION_ID]
        entry.runtime_data = SimpleNamespace(
            stations={"subentry": SimpleNamespace(coordinator=coordinator)}
        )
        hass = SimpleNamespace(data={DOMAIN: {"entry_1": {"coordinator": coordinator}}})
        added_entities = []

        def _add_entities(entities, update_before_add=False, *, config_subentry_id=None):
            assert config_subentry_id == "subentry"
            added_entities.extend(entities)
            assert update_before_add is False

        asyncio.run(async_setup_entry(hass, entry, _add_entities))

        unique_ids = {entity._attr_unique_id for entity in added_entities}
        assert {
            "12345_open_closed",
            "12345_service_1",
            "12345_service_8",
        } == unique_ids
        open_closed = next(
            entity for entity in added_entities if isinstance(entity, StationOpenClosedBinarySensor)
        )
        assert open_closed._unrecorded_attributes == frozenset({MATCH_ALL})
        assert sum(isinstance(entity, StationServiceBinarySensor) for entity in added_entities) == 2

    def test_discovers_schedule_and_service_once_after_refresh(self):
        listeners = []
        unload_callbacks = []
        coordinator = SimpleNamespace(
            data={"station_info": {}, "opening_hours": [], "services": []},
            hass=SimpleNamespace(),
            async_add_listener=lambda listener: (
                listeners.append(listener) or (lambda: listeners.remove(listener))
            ),
        )
        entry = SimpleNamespace(
            entry_id="entry_1",
            data={CONF_STATION_ID: "12345"},
            async_on_unload=unload_callbacks.append,
        )
        coordinator.subentry = entry
        coordinator.station_id = entry.data[CONF_STATION_ID]
        entry.runtime_data = SimpleNamespace(
            stations={"subentry": SimpleNamespace(coordinator=coordinator)}
        )
        hass = SimpleNamespace(data={DOMAIN: {"entry_1": {"coordinator": coordinator}}})
        batches = []
        asyncio.run(
            async_setup_entry(
                hass,
                entry,
                lambda entities, update_before_add=False, **kwargs: batches.append(list(entities)),
            )
        )
        assert batches == []
        coordinator.data = _sample_station_data()
        listeners[0]()
        assert {entity._attr_unique_id for entity in batches[-1]} == {
            "12345_open_closed",
            "12345_service_1",
            "12345_service_8",
        }
        batch_count = len(batches)
        listeners[0]()
        coordinator.data["services"] = []
        coordinator.data["opening_hours"] = []
        listeners[0]()
        coordinator.data = _sample_station_data()
        listeners[0]()
        assert len(batches) == batch_count
        unload_callbacks[0]()
        assert listeners == []


class TestOpenClosedSensor:
    def test_no_schedule_is_closed_and_unavailable(self):
        sensor = StationOpenClosedBinarySensor.__new__(StationOpenClosedBinarySensor)
        sensor.coordinator = SimpleNamespace(data={})

        assert sensor.is_on is False
        assert sensor.available is False

    def test_closed_day_is_off(self, monkeypatch):
        sensor = StationOpenClosedBinarySensor.__new__(StationOpenClosedBinarySensor)
        sensor.coordinator = SimpleNamespace(
            data={"opening_hours": [{"giornoSettimanaId": 1, "flagChiusura": True}]}
        )
        monkeypatch.setattr(
            binary_sensor_module.dt_util,
            "now",
            lambda: datetime(2025, 3, 17, 12, 0),
        )

        assert sensor.is_on is False

    def test_h24_day_is_on(self, monkeypatch):
        sensor = StationOpenClosedBinarySensor.__new__(StationOpenClosedBinarySensor)
        sensor.coordinator = SimpleNamespace(
            data={"opening_hours": [{"giornoSettimanaId": 1, "flagH24": True}]}
        )
        monkeypatch.setattr(
            binary_sensor_module.dt_util,
            "now",
            lambda: datetime(2025, 3, 17, 12, 0),
        )

        assert sensor.is_on is True

    def test_regular_schedule_delegates_to_schedule_open(self, monkeypatch):
        sensor = StationOpenClosedBinarySensor.__new__(StationOpenClosedBinarySensor)
        sensor.coordinator = SimpleNamespace(
            data={
                "opening_hours": [
                    {
                        "giornoSettimanaId": 1,
                        "flagOrarioContinuato": True,
                        "oraAperturaOrarioContinuato": "08:00",
                        "oraChiusuraOrarioContinuato": "20:00",
                    }
                ]
            }
        )
        monkeypatch.setattr(
            binary_sensor_module.dt_util,
            "now",
            lambda: datetime(2025, 3, 17, 12, 0),
        )

        assert sensor.is_on is True

    def test_yesterday_overnight_spill_is_open_until_close_boundary(self, monkeypatch):
        timezone = ZoneInfo("Europe/Rome")
        sensor = StationOpenClosedBinarySensor.__new__(StationOpenClosedBinarySensor)
        sensor.coordinator = SimpleNamespace(
            data={
                "opening_hours": [
                    {
                        "giornoSettimanaId": 7,
                        "flagOrarioContinuato": True,
                        "oraAperturaOrarioContinuato": "22:00",
                        "oraChiusuraOrarioContinuato": "02:00",
                    }
                ]
            }
        )

        monkeypatch.setattr(
            binary_sensor_module.dt_util,
            "now",
            lambda: datetime(2025, 3, 17, 1, 59, tzinfo=timezone),
        )
        assert sensor.is_on is True

        monkeypatch.setattr(
            binary_sensor_module.dt_util,
            "now",
            lambda: datetime(2025, 3, 17, 2, 0, tzinfo=timezone),
        )
        assert sensor.is_on is False

    def test_today_overnight_is_open_at_open_boundary(self, monkeypatch):
        sensor = StationOpenClosedBinarySensor.__new__(StationOpenClosedBinarySensor)
        sensor.coordinator = SimpleNamespace(
            data={
                "opening_hours": [
                    {
                        "giornoSettimanaId": 1,
                        "flagOrarioContinuato": True,
                        "oraAperturaOrarioContinuato": "22:00",
                        "oraChiusuraOrarioContinuato": "02:00",
                    }
                ]
            }
        )
        monkeypatch.setattr(
            binary_sensor_module.dt_util,
            "now",
            lambda: datetime(2025, 3, 17, 22, 0),
        )

        assert sensor.is_on is True


class TestServiceBinarySensor:
    def test_service_entity_uses_description(self):
        coordinator = SimpleNamespace(data=_sample_station_data(), hass=SimpleNamespace())
        entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
        description = next(d for d in SERVICE_BINARY_SENSOR_DESCRIPTIONS if d.key == "8")
        entity = StationServiceBinarySensor(coordinator, entry, description)

        assert entity._attr_unique_id == "12345_service_8"
        assert entity._attr_has_entity_name is True
        assert entity.entity_description is description
        assert description.translation_key == "wifi"
        assert description.entity_category == EntityCategory.DIAGNOSTIC
        assert description.entity_registry_enabled_default is False
        assert entity.is_on is True

        coordinator.data = {"services": ["99"]}
        assert entity.is_on is False

    def test_service_sensor_without_data_is_off(self):
        coordinator = SimpleNamespace(data=None, hass=SimpleNamespace())
        entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
        entity = StationServiceBinarySensor(
            coordinator, entry, SERVICE_BINARY_SENSOR_DESCRIPTIONS[0]
        )

        assert entity.is_on is False


def test_open_closed_sensor_caches_state_reschedules_and_checks_coordinator_availability(
    monkeypatch,
):
    from custom_components.osservaprezzi_carburanti import entity as entity_module

    unsubs = []
    scheduled = []

    def fake_track_point(hass, cb, point):
        scheduled.append(point)
        return lambda: unsubs.append(point)

    monkeypatch.setattr(entity_module, "async_track_point_in_utc_time", fake_track_point)
    monkeypatch.setattr(entity_module.dt_util, "as_utc", lambda value: value)
    monkeypatch.setattr(entity_module.dt_util, "as_local", lambda value: value)
    monkeypatch.setattr(binary_sensor_module.dt_util, "as_local", lambda value: value)
    monkeypatch.setattr(entity_module.dt_util, "now", lambda: datetime(2026, 6, 1, 12, 0))
    monkeypatch.setattr(binary_sensor_module.dt_util, "now", lambda: datetime(2026, 6, 1, 12, 0))

    coordinator = SimpleNamespace(
        data=_sample_station_data(), hass="hass", last_update_success=True
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    sensor = StationOpenClosedBinarySensor(coordinator, entry)
    sensor.async_write_ha_state = lambda: None

    assert sensor.is_on is True
    assert sensor.available is True

    asyncio.run(sensor.async_added_to_hass())
    assert len(scheduled) == 1

    # Coordinator update replaces existing timer and refreshes cached open state.
    sensor._handle_coordinator_update()
    assert len(unsubs) == 1
    assert len(scheduled) == 2

    # Transition tick at 20:00 flips cached state to False without re-reading now() on is_on.
    sensor._handle_time_tick(datetime(2026, 6, 1, 20, 0))
    assert sensor.is_on is False

    # Failed coordinator marks entity unavailable even with valid schedule.
    coordinator.last_update_success = False
    assert sensor.available is False


def test_open_closed_extra_state_attributes(monkeypatch):
    monkeypatch.setattr(binary_sensor_module.dt_util, "now", lambda: datetime(2026, 6, 1, 12, 0))
    coordinator = SimpleNamespace(data={"opening_hours": []}, hass="hass", last_update_success=True)
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    sensor = StationOpenClosedBinarySensor(coordinator, entry)

    assert sensor.extra_state_attributes == {
        "self_service_available": None,
        "served_available": None,
        "today_schedule": None,
        "today_schedule_status": "unavailable",
    }

    coordinator.data["opening_hours"] = [
        {"giornoSettimanaId": 1, "flagChiusura": True, "flagSelf": True, "flagServito": False}
    ]
    assert sensor.extra_state_attributes == {
        "self_service_available": True,
        "served_available": False,
        "today_schedule": None,
        "today_schedule_status": "closed",
    }

    coordinator.data["opening_hours"] = [{"giornoSettimanaId": 1, "flagH24": True}]
    assert sensor.extra_state_attributes == {
        "self_service_available": None,
        "served_available": None,
        "today_schedule": "24/7",
        "today_schedule_status": "always_open",
    }

    coordinator.data["opening_hours"] = [
        {
            "giornoSettimanaId": 1,
            "oraAperturaMattina": "08:00",
            "oraChiusuraMattina": "12:00",
            "oraAperturaPomeriggio": "15:00",
            "oraChiusuraPomeriggio": "19:00",
            "flagSelf": True,
            "flagServito": True,
        }
    ]
    assert sensor.extra_state_attributes == {
        "self_service_available": True,
        "served_available": True,
        "today_schedule": "08:00-12:00, 15:00-19:00",
        "today_schedule_status": "scheduled",
    }

    for schedule in ({}, {"flagNonComunicato": True, "flagH24": True}):
        coordinator.data["opening_hours"] = [{"giornoSettimanaId": 1, **schedule}]
        assert sensor.extra_state_attributes == {
            "self_service_available": None,
            "served_available": None,
            "today_schedule": None,
            "today_schedule_status": "unavailable",
        }


@pytest.mark.parametrize("closed_on_sunday", [False, True])
def test_open_closed_refreshes_schedule_at_midnight(monkeypatch, closed_on_sunday):
    from custom_components.osservaprezzi_carburanti import entity as entity_module

    rome = ZoneInfo("Europe/Rome")
    utc = ZoneInfo("UTC")
    now = datetime(2026, 3, 28, 19, 0, tzinfo=rome)
    midnight = datetime(2026, 3, 29, tzinfo=rome)
    saturday = {
        "giornoSettimanaId": 6,
        "flagOrarioContinuato": True,
        "oraAperturaOrarioContinuato": "07:00",
        "oraChiusuraOrarioContinuato": "19:00",
    }
    sunday = (
        {"giornoSettimanaId": 7, "flagChiusura": True}
        if closed_on_sunday
        else {**saturday, "giornoSettimanaId": 7, "oraAperturaOrarioContinuato": "08:00"}
    )
    coordinator = SimpleNamespace(data={"opening_hours": [saturday, sunday]}, hass="hass")
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    timers = []
    writes = []
    monkeypatch.setattr(binary_sensor_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(entity_module.dt_util, "as_local", lambda value: value.astimezone(rome))
    monkeypatch.setattr(entity_module.dt_util, "as_utc", lambda value: value.astimezone(utc))
    sensor = StationOpenClosedBinarySensor(coordinator, entry)

    def track_point(hass, callback, point):
        timers.append((callback, point))
        return lambda: None

    monkeypatch.setattr(entity_module, "async_track_point_in_utc_time", track_point)
    sensor.async_write_ha_state = lambda: writes.append(sensor.extra_state_attributes)

    assert sensor.extra_state_attributes["today_schedule"] == "07:00-19:00"
    assert sensor._next_transition_time() == midnight
    sensor._schedule_transition()
    assert timers == [(sensor._handle_time_tick, midnight.astimezone(utc))]

    now = midnight
    callback, point = timers[0]
    callback(point)

    assert sensor.is_on is False
    assert len(writes) == 1
    assert writes[0]["today_schedule"] == (None if closed_on_sunday else "08:00-19:00")
    assert writes[0]["today_schedule_status"] == ("closed" if closed_on_sunday else "scheduled")
    assert len(timers) == 2
    next_tick = (
        datetime(2026, 3, 30, tzinfo=rome)
        if closed_on_sunday
        else datetime(2026, 3, 29, 8, 0, tzinfo=rome)
    )
    assert timers[1] == (sensor._handle_time_tick, next_tick.astimezone(utc))


def test_open_closed_midnight_timer_requires_valid_schedule(monkeypatch):
    now = datetime(2026, 6, 1, 12, 0)
    coordinator = SimpleNamespace(
        data={
            "opening_hours": [{"giornoSettimanaId": day, "flagH24": True} for day in range(1, 8)]
        },
        hass="hass",
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    sensor = StationOpenClosedBinarySensor(coordinator, entry)

    assert sensor._next_transition_time(now) == datetime(2026, 6, 2)
    monkeypatch.setattr(binary_sensor_module.dt_util, "now", lambda: now)
    for data in ({}, {"opening_hours": [{"giornoSettimanaId": 1, "flagChiusura": True}]}):
        coordinator.data = data
        assert sensor._next_transition_time(now) is None
        sensor._schedule_transition()
        assert sensor._time_listener is None
