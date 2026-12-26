"""Tests for binary sensor entities."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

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
        assert [{entity._attr_unique_id for entity in batch} for batch in batches] == [
            {"12345_using_cached_data"},
            {"hub_csv_registry_stale"},
        ]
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
            lambda: datetime(2025, 3, 17, 22, 0, tzinfo=UTC),
        )

        assert sensor.is_on is True


class TestServiceBinarySensor:
    def test_service_entity_switches_off_when_service_is_removed(self):
        coordinator = SimpleNamespace(data={"services": [{"id": 8}]}, hass=SimpleNamespace())
        entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
        description = next(d for d in SERVICE_BINARY_SENSOR_DESCRIPTIONS if d.key == "8")
        entity = StationServiceBinarySensor(coordinator, entry, description)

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
    monkeypatch.setattr(
        entity_module.dt_util, "now", lambda: datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    )
    monkeypatch.setattr(
        binary_sensor_module.dt_util, "now", lambda: datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    )

    coordinator = SimpleNamespace(
        data=_sample_station_data(), hass=MagicMock(), last_update_success=True
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    sensor = StationOpenClosedBinarySensor(coordinator, entry)
    sensor.async_write_ha_state = lambda: None

    assert sensor.is_on is True
    assert sensor.available is True

    asyncio.run(sensor.async_added_to_hass())
    assert len(scheduled) == 1

    # Unchanged coordinator update preserves the armed timer without churn.
    sensor._handle_coordinator_update()
    assert len(unsubs) == 0
    assert len(scheduled) == 1

    # Changed schedule replaces existing timer and refreshes cached open state.
    coordinator.data["opening_hours"][0]["oraChiusuraOrarioContinuato"] = "21:00"
    sensor._handle_coordinator_update()
    assert len(unsubs) == 1
    assert len(scheduled) == 2

    # Transition tick at 21:00 flips cached state to False without re-reading now() on is_on.
    sensor._handle_time_tick(datetime(2026, 6, 1, 21, 0, tzinfo=UTC))
    assert sensor.is_on is False
    coordinator.hass.bus.async_fire.assert_called_once_with(
        binary_sensor_module.EVENT_STATION_OPENING_CHANGED,
        {"station_id": "12345", "is_open": False},
    )

    # Failed coordinator marks entity unavailable even with valid schedule.
    coordinator.last_update_success = False
    assert sensor.available is False


def test_open_closed_extra_state_attributes(monkeypatch):
    monkeypatch.setattr(
        binary_sensor_module.dt_util, "now", lambda: datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    )
    coordinator = SimpleNamespace(data={"opening_hours": []}, hass="hass", last_update_success=True)
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    sensor = StationOpenClosedBinarySensor(coordinator, entry)

    coordinator.data["opening_hours"] = [
        {
            "giornoSettimanaId": 1,
            "oraAperturaMattina": "08:00",
            "oraChiusuraMattina": "12:00",
            "oraAperturaPomeriggio": "15:00",
            "oraChiusuraPomeriggio": "19:00",
            "flagSelf": True,
            "flagServito": False,
        }
    ]
    result = sensor.extra_state_attributes
    weekly = result.pop("weekly_schedule")
    assert len(weekly) == 8
    assert weekly["monday"] == {"status": "scheduled", "hours": "08:00-12:00, 15:00-19:00"}
    assert weekly["holidays"] == {"status": "unavailable", "hours": None}
    assert result == {
        "is_holiday_today": False,
        "self_service_h24": False,
        "self_service_available": True,
        "served_available": False,
        "today_schedule": "08:00-12:00, 15:00-19:00",
        "today_schedule_status": "scheduled",
    }

    coordinator.data["opening_hours"] = [
        {"giornoSettimanaId": 1, "flagNonComunicato": True, "flagH24": True}
    ]
    result = sensor.extra_state_attributes
    del result["weekly_schedule"]
    assert result == {
        "is_holiday_today": False,
        "self_service_h24": False,
        "self_service_available": None,
        "served_available": None,
        "today_schedule": None,
        "today_schedule_status": "unavailable",
    }


def test_self_service_on_a_staffed_holiday_closure(monkeypatch):
    monkeypatch.setattr(
        binary_sensor_module.dt_util, "now", lambda: datetime(2026, 6, 2, 12, tzinfo=UTC)
    )
    coordinator = SimpleNamespace(
        data={"opening_hours": [{"giornoSettimanaId": 8, "flagChiusura": True, "flagSelf": True}]},
        hass="hass",
        last_update_success=True,
    )
    sensor = StationOpenClosedBinarySensor(
        coordinator, SimpleNamespace(data={CONF_STATION_ID: "12345"})
    )

    assert sensor.available
    assert sensor.is_on is False
    state = sensor.extra_state_attributes
    assert state["self_service_h24"] is True
    assert state["is_holiday_today"] is True
    assert state["weekly_schedule"]["holidays"] == {"status": "closed", "hours": None}


def test_open_closed_refreshes_schedule_at_midnight(monkeypatch):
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
    sunday = {**saturday, "giornoSettimanaId": 7, "oraAperturaOrarioContinuato": "08:00"}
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
    assert writes[0]["today_schedule"] == "08:00-19:00"
    assert writes[0]["today_schedule_status"] == "scheduled"
    assert len(timers) == 2
    next_tick = datetime(2026, 3, 29, 8, 0, tzinfo=rome)
    assert timers[1] == (sensor._handle_time_tick, next_tick.astimezone(utc))


def test_open_closed_midnight_timer_requires_valid_schedule(monkeypatch):
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    coordinator = SimpleNamespace(
        data={
            "opening_hours": [{"giornoSettimanaId": day, "flagH24": True} for day in range(1, 8)]
        },
        hass="hass",
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    sensor = StationOpenClosedBinarySensor(coordinator, entry)

    assert sensor._next_transition_time(now) == datetime(2026, 6, 2, tzinfo=UTC)
    monkeypatch.setattr(binary_sensor_module.dt_util, "now", lambda: now)
    for data in ({}, {"opening_hours": [{"giornoSettimanaId": 1, "flagChiusura": True}]}):
        coordinator.data = data
        assert sensor._next_transition_time(now) is None
        sensor._schedule_transition()
        assert sensor._time_listener is None
