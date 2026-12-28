"""Tests for pure sensor helper functions."""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, ".")

from custom_components.osservaprezzi_carburanti import entity as entity_module
from custom_components.osservaprezzi_carburanti import sensor as sensor_module
from custom_components.osservaprezzi_carburanti.const import CONF_STATION_ID, DOMAIN, HUB_UNIQUE_ID
from custom_components.osservaprezzi_carburanti.entity import _get_available_service_ids
from custom_components.osservaprezzi_carburanti.runtime import OsservaprezziRuntimeData
from custom_components.osservaprezzi_carburanti.schedule import (
    HOLIDAY_SCHEDULE_ID,
    _compute_easter,
    _parse_time,
    find_schedule_for_day,
    has_valid_opening_hours,
    is_italian_holiday,
    schedule_intervals_for_date,
)
from custom_components.osservaprezzi_carburanti.sensor import (
    OsservaprezziStationSensor,
    StationLocationSensor,
    StationNextChangeSensor,
    _fuel_icon_category,
    _price_metadata,
    async_setup_entry,
)


def _sample_station_data():
    return {
        "fuels": {
            "gasolio_self": {
                "price": 1.701,
                "last_update": "2026-06-01T08:00:00+02:00",
                "validity_date": "2026-06-01T08:00:00+02:00",
                "previous_price": 1.755,
                "price_changed_at": "2026-05-31T08:00:00+02:00",
            },
            "benzina_servito": {"price": 1.899},
        },
        "station_info": {
            "id": "12345",
            "name": "Station Alpha",
            "company": "Example Srl",
            "nomeImpianto": "Alpha Fuel",
            "brand": "Brand X",
            "address": "Via Roma 1",
            "station_type": "Stradale",
            "municipality": "Roma",
            "province": "RM",
            "operator": "Example Srl",
            "coordinate_source": "registry_csv",
            "latitude": 41.902782,
            "longitude": 12.496366,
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


@pytest.fixture(autouse=True)
def local_schedule_datetime(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "as_local", lambda value: value)


class TestEntitySetupRegression:
    def test_discovers_only_new_valid_entities_after_refresh(self):
        listeners = []
        unload_callbacks = []
        coordinator = SimpleNamespace(
            data=_sample_station_data(),
            hass=SimpleNamespace(),
            async_add_listener=lambda listener: (
                listeners.append(listener) or (lambda: listeners.remove(listener))
            ),
        )
        entry = SimpleNamespace(
            entry_id="entry_1",
            options={},
            data={CONF_STATION_ID: "12345"},
            async_on_unload=unload_callbacks.append,
        )
        coordinator.subentry = entry
        coordinator.station_id = entry.data[CONF_STATION_ID]
        entry.runtime_data = OsservaprezziRuntimeData(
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
        initial_ids = {entity._attr_unique_id for entity in batches[0]}
        coordinator.data["fuels"]["gpl_self"] = {"price": 0.799}
        coordinator.data["fuels"]["malformed"] = {"price": 1.0}
        coordinator.data["station_info"]["phoneNumber"] = "+3906123456"
        listeners[0]()
        assert {entity._attr_unique_id for entity in batches[-1]} == {
            "12345_gpl_self",
            "12345_phoneNumber",
        }
        batch_count = len(batches)
        listeners[0]()
        del coordinator.data["fuels"]["gpl_self"]
        listeners[0]()
        coordinator.data["fuels"]["gpl_self"] = {"price": 0.8}
        listeners[0]()
        assert len(batches) == batch_count
        assert initial_ids.isdisjoint({"12345_gpl_self", "12345_phoneNumber"})
        for unsubscribe in unload_callbacks:
            unsubscribe()
        assert listeners == []

    @pytest.mark.parametrize(
        ("supports_via_device_id", "hub_device_id"), [(True, None), (False, "hub_device")]
    )
    def test_station_device_hub_link(self, monkeypatch, supports_via_device_id, hub_device_id):
        monkeypatch.setattr(entity_module, "_SUPPORTS_VIA_DEVICE_ID", supports_via_device_id)
        coordinator = SimpleNamespace(
            data=None,
            config_entry=SimpleNamespace(
                runtime_data=OsservaprezziRuntimeData(stations={}, hub_device_id=hub_device_id)
            ),
        )
        subentry = SimpleNamespace(data={CONF_STATION_ID: "12345"})

        device_info = StationLocationSensor(coordinator, subentry).device_info

        assert device_info["via_device"] == (DOMAIN, HUB_UNIQUE_ID)
        assert "via_device_id" not in device_info

    def test_price_sensor_preserves_fuel_acronyms_in_translation(self):
        coordinator = SimpleNamespace(
            data={"fuels": {"GPL_E5_servito": {"price": 0.9}}},
            hass=SimpleNamespace(),
        )
        entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})

        entity = OsservaprezziStationSensor(coordinator, entry, "GPL_E5_servito")

        assert entity._attr_translation_key == "fuel_price_lpg_served"
        assert entity._attr_translation_placeholders == {"fuel": "GPL E5"}
        assert entity.extra_state_attributes["fuel_type_name"] == "GPL E5"

    def test_location_sensor_exposes_registry_enrichment(self):
        coordinator = SimpleNamespace(data=_sample_station_data(), hass=SimpleNamespace())
        entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
        location = StationLocationSensor(coordinator, entry)

        assert location.extra_state_attributes["latitude"] == 41.902782
        assert location.extra_state_attributes["municipality"] == "Roma"
        assert location.extra_state_attributes["province"] == "RM"
        assert location.extra_state_attributes["station_type"] == "Stradale"
        assert location.extra_state_attributes["operator"] == "Example Srl"
        assert location.extra_state_attributes["coordinate_source"] == "registry_csv"

    def test_location_sensor_unavailable_without_coordinates(self):
        coordinator = SimpleNamespace(
            data={"station_info": {"name": "Station"}},
            hass=SimpleNamespace(),
        )
        entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})

        entity = StationLocationSensor(coordinator, entry)

        assert entity.native_value == "Station"
        assert entity.available is False

    def test_schedule_entity_registers_and_removes_timer(self, monkeypatch):
        unsubscribe = Mock()
        track_point = Mock(return_value=unsubscribe)
        monkeypatch.setattr(entity_module, "async_track_point_in_utc_time", track_point)
        monkeypatch.setattr(entity_module.dt_util, "as_utc", lambda value: value)
        monkeypatch.setattr(
            sensor_module.dt_util, "now", lambda: datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
        )
        coordinator = SimpleNamespace(data=_sample_station_data(), hass="hass")
        entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
        entity = StationNextChangeSensor(coordinator, entry)

        asyncio.run(entity.async_added_to_hass())
        track_point.assert_called_once_with(
            "hass", entity._handle_time_tick, datetime(2026, 6, 1, 20, tzinfo=UTC)
        )
        asyncio.run(entity.async_will_remove_from_hass())
        assert entity._time_listener is None
        unsubscribe.assert_called_once_with()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("07:30", time(7, 30)),
        ("8:00", time(8)),
        ("07.30", time(7, 30)),
        ("7", time(7)),
        ("00:00", time(0)),
        ("24:00", time(0)),
        ("24:00:00", time(0)),
        ("24.00", time(0)),
        ("24", time(0)),
        (None, None),
        ("abc", None),
        ("1:2:3:4", None),
    ],
)
def test_parse_time(raw, expected):
    assert _parse_time(raw) == expected


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2023, date(2023, 4, 9)),
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
    ],
)
def test_compute_easter(year, expected):
    assert _compute_easter(year) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2025, 1, 1), True),
        (date(2025, 1, 6), True),
        (date(2025, 3, 15), False),
        (date(2025, 4, 20), True),
        (date(2025, 4, 21), True),
        (date(2025, 4, 25), True),
        (date(2025, 5, 1), True),
        (date(2025, 6, 2), True),
        (date(2025, 8, 15), True),
        (date(2025, 10, 4), False),
        (date(2026, 10, 3), False),
        (date(2026, 10, 4), True),
        (date(2026, 10, 5), False),
        (date(2027, 10, 4), True),
        (date(2025, 11, 1), True),
        (date(2025, 12, 8), True),
        (date(2025, 12, 25), True),
        (date(2025, 12, 26), True),
    ],
)
def testis_italian_holiday(day, expected):
    assert is_italian_holiday(day) is expected


class TestScheduleIntervals:
    def test_overnight_interval_uses_next_local_date(self):
        timezone = ZoneInfo("Europe/Rome")
        schedule = {
            "flagOrarioContinuato": True,
            "oraAperturaOrarioContinuato": "22:00",
            "oraChiusuraOrarioContinuato": "02:00",
        }

        assert schedule_intervals_for_date(schedule, date(2025, 3, 29), timezone) == [
            (
                datetime(2025, 3, 29, 22, 0, tzinfo=timezone),
                datetime(2025, 3, 30, 2, 0, tzinfo=timezone),
            )
        ]

    def test_h24_respects_dst_local_midnights(self):
        timezone = ZoneInfo("Europe/Rome")
        [(opens_at, closes_at)] = schedule_intervals_for_date(
            {"flagH24": True}, date(2025, 3, 30), timezone
        )

        assert opens_at == datetime(2025, 3, 30, 0, 0, tzinfo=timezone)
        assert closes_at == datetime(2025, 3, 31, 0, 0, tzinfo=timezone)
        assert closes_at.utcoffset() != opens_at.utcoffset()

    def test_incomplete_interval_is_ignored(self):
        assert (
            schedule_intervals_for_date(
                {
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "08:00",
                },
                date(2025, 3, 30),
                ZoneInfo("Europe/Rome"),
            )
            == []
        )


class TestFindScheduleForDay:
    def test_returns_none_for_missing_day(self):
        opening_hours = [
            {"giornoSettimanaId": 1},
        ]
        result = find_schedule_for_day(opening_hours, 5, date(2025, 3, 17))
        assert result is None

    def test_uses_holiday_schedule_on_holiday(self):
        opening_hours = [
            {"giornoSettimanaId": 1, "flagChiusura": True},
            {
                "giornoSettimanaId": HOLIDAY_SCHEDULE_ID,
                "flagOrarioContinuato": True,
                "oraAperturaOrarioContinuato": "08:00",
                "oraChiusuraOrarioContinuato": "13:00",
            },
        ]
        result = find_schedule_for_day(opening_hours, 1, date(2025, 1, 1))
        assert result is not None
        assert result["giornoSettimanaId"] == HOLIDAY_SCHEDULE_ID

    @pytest.mark.parametrize("day", [date(2026, 10, 4), date(2027, 10, 4)])
    def test_uses_holiday_schedule_on_saint_francis_day(self, day):
        monday = {"giornoSettimanaId": 1, "flagH24": True}
        sunday = {"giornoSettimanaId": 7, "flagChiusura": True}
        holiday = {
            "giornoSettimanaId": HOLIDAY_SCHEDULE_ID,
            "flagOrarioContinuato": True,
            "oraAperturaOrarioContinuato": "08:00",
            "oraChiusuraOrarioContinuato": "13:00",
        }
        assert find_schedule_for_day([monday, sunday, holiday], day.isoweekday(), day) is holiday

    @pytest.mark.parametrize("sunday_reported", [True, False])
    def test_unreported_holiday_falls_back_to_regular_hours(self, sunday_reported):
        weekday = {"giornoSettimanaId": 3, "flagH24": True}
        sunday = {"giornoSettimanaId": 7, "flagNonComunicato": not sunday_reported}
        holiday = {"giornoSettimanaId": 8, "flagNonComunicato": True}
        assert find_schedule_for_day([weekday, sunday, holiday], 3, date(2025, 1, 1)) is (
            sunday if sunday_reported else weekday
        )

    def test_regular_day_ignores_holiday_schedule(self):
        opening_hours = [
            {
                "giornoSettimanaId": 1,
                "flagOrarioContinuato": True,
                "oraAperturaOrarioContinuato": "08:00",
                "oraChiusuraOrarioContinuato": "20:00",
            },
            {"giornoSettimanaId": HOLIDAY_SCHEDULE_ID, "flagChiusura": True},
        ]
        result = find_schedule_for_day(opening_hours, 1, date(2025, 3, 17))
        assert result is not None
        assert result["giornoSettimanaId"] == 1


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        pytest.param(None, False, id="no-data"),
        pytest.param({}, False, id="empty-data"),
        pytest.param({"opening_hours": []}, False, id="empty-schedule"),
        pytest.param({"opening_hours": [{"flagH24": True}]}, True, id="h24"),
        pytest.param(
            {"opening_hours": [{"flagNonComunicato": True, "flagH24": True}]},
            False,
            id="uncommunicated",
        ),
        pytest.param(
            {
                "opening_hours": [
                    {
                        "flagOrarioContinuato": True,
                        "oraAperturaOrarioContinuato": "08:00",
                        "oraChiusuraOrarioContinuato": "20:00",
                    }
                ]
            },
            True,
            id="continuous",
        ),
        pytest.param(
            {
                "opening_hours": [
                    {
                        "oraAperturaMattina": "07:00",
                        "oraChiusuraMattina": "12:00",
                        "oraAperturaPomeriggio": "15:00",
                        "oraChiusuraPomeriggio": "19:00",
                    }
                ]
            },
            True,
            id="split",
        ),
        pytest.param({"opening_hours": [{"flagChiusura": True}]}, False, id="closed"),
        pytest.param({"opening_hours": [{}]}, False, id="missing-times"),
        pytest.param(
            {
                "opening_hours": [
                    {
                        "flagOrarioContinuato": True,
                        "oraAperturaOrarioContinuato": "08:00",
                    }
                ]
            },
            False,
            id="missing-close",
        ),
    ],
)
def test_has_valid_opening_hours(data, expected):
    assert has_valid_opening_hours(data) is expected


@pytest.mark.parametrize(
    ("fuel", "category"),
    [("Gasolio", "diesel"), ("Diesel", "diesel"), ("Metano", "methane")],
)
def test_fuel_icon_category(fuel, category):
    assert _fuel_icon_category(fuel) == category


class TestPriceMetadata:
    def test_reports_delta_direction_and_staleness(self, monkeypatch):
        updated_at = datetime(2026, 7, 27, 10, 0, tzinfo=UTC)
        monkeypatch.setattr(sensor_module.dt_util, "parse_datetime", lambda value: updated_at)
        monkeypatch.setattr(
            sensor_module.dt_util,
            "now",
            lambda: datetime(2026, 7, 28, 11, 0, tzinfo=UTC),
        )

        result = _price_metadata(
            price=1.801,
            previous_price=1.755,
            last_update="2026-07-27T10:00:00+00:00",
            stale_hours=24,
        )

        assert result == {
            "price_delta": 0.046,
            "price_direction": "up",
            "price_is_stale": True,
            "price_is_suspect": False,
        }


class TestGetAvailableServiceIds:
    def test_normalizes_mixed_service_payloads(self):
        services = [{"id": 1}, "2", 3, {"id": "4"}, {"other": "ignored"}]
        assert _get_available_service_ids(services) == {"1", "2", "3", "4"}


class TestNextChangeH24:
    def test_h24_only_today_closes_at_next_closed_midnight(self, monkeypatch):
        sensor = StationNextChangeSensor.__new__(StationNextChangeSensor)
        opening_hours = [
            {"giornoSettimanaId": 1, "flagH24": True},
            {"giornoSettimanaId": 2, "flagChiusura": True},
        ]
        sensor.coordinator = SimpleNamespace(data={"opening_hours": opening_hours})
        fixed_now = datetime(2025, 3, 17, 12, 0, tzinfo=UTC)

        import custom_components.osservaprezzi_carburanti.sensor as sensor_module

        monkeypatch.setattr(sensor_module.dt_util, "now", lambda: fixed_now)

        change_type, change_time = sensor._compute_next_change()

        assert change_type == "closes_at"
        assert change_time == datetime(2025, 3, 18, 0, 0, tzinfo=UTC)

    def test_all_week_h24_is_always_open(self, monkeypatch):
        sensor = StationNextChangeSensor.__new__(StationNextChangeSensor)
        opening_hours = [{"giornoSettimanaId": weekday, "flagH24": True} for weekday in range(1, 8)]
        sensor.coordinator = SimpleNamespace(data={"opening_hours": opening_hours})
        fixed_now = datetime(2025, 3, 17, 12, 0, tzinfo=UTC)

        import custom_components.osservaprezzi_carburanti.sensor as sensor_module

        monkeypatch.setattr(sensor_module.dt_util, "now", lambda: fixed_now)

        change_type, change_time = sensor._compute_next_change()

        assert change_type == "always_open"
        assert change_time is None


class TestNextChangeSensor:
    def _sensor(self, opening_hours):
        sensor = StationNextChangeSensor.__new__(StationNextChangeSensor)
        sensor.coordinator = SimpleNamespace(data={"opening_hours": opening_hours})
        sensor._next_change = ("no_schedule", None)
        sensor._next_change_now = None
        return sensor

    def test_currently_open_continuous_closes_today(self, monkeypatch):
        sensor = self._sensor(
            [
                {
                    "giornoSettimanaId": 1,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "08:00",
                    "oraChiusuraOrarioContinuato": "20:00",
                }
            ]
        )
        monkeypatch.setattr(
            sensor_module.dt_util, "now", lambda: datetime(2025, 3, 17, 12, 0, tzinfo=UTC)
        )
        monkeypatch.setattr(sensor_module.dt_util, "as_utc", lambda value: value)
        sensor._refresh_next_change()

        assert sensor.native_value == datetime(2025, 3, 17, 20, tzinfo=UTC)
        assert sensor.extra_state_attributes == {"change_type": "closes_at"}

    def test_cached_next_change_is_computed_once_for_property_reads(self, monkeypatch):
        sensor = self._sensor(
            [
                {
                    "giornoSettimanaId": 1,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "08:00",
                    "oraChiusuraOrarioContinuato": "20:00",
                }
            ]
        )
        now = datetime(2025, 3, 17, 12, 0, tzinfo=UTC)
        monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)
        calls = 0
        compute = sensor._compute_next_change

        def counted_compute(value=None):
            nonlocal calls
            calls += 1
            return compute(value)

        sensor._compute_next_change = counted_compute
        sensor._refresh_next_change()
        assert sensor.native_value == sensor_module.dt_util.as_utc(sensor._next_change[1])
        assert sensor.extra_state_attributes["change_type"] == "closes_at"
        assert calls == 1

        sensor.async_write_ha_state = lambda: None
        sensor._handle_time_tick(now + timedelta(minutes=1))
        assert calls == 2

    def test_currently_open_split_closes_next_period(self, monkeypatch):
        sensor = self._sensor(
            [
                {
                    "giornoSettimanaId": 1,
                    "oraAperturaMattina": "08:00",
                    "oraChiusuraMattina": "12:00",
                    "oraAperturaPomeriggio": "15:00",
                    "oraChiusuraPomeriggio": "19:00",
                }
            ]
        )
        monkeypatch.setattr(
            sensor_module.dt_util, "now", lambda: datetime(2025, 3, 17, 16, 0, tzinfo=UTC)
        )

        assert sensor._compute_next_change() == (
            "closes_at",
            datetime(2025, 3, 17, 19, 0, tzinfo=UTC),
        )

    def test_closed_now_opens_later_today(self, monkeypatch):
        sensor = self._sensor(
            [
                {
                    "giornoSettimanaId": 1,
                    "oraAperturaMattina": "08:00",
                    "oraChiusuraMattina": "12:00",
                    "oraAperturaPomeriggio": "15:00",
                    "oraChiusuraPomeriggio": "19:00",
                }
            ]
        )
        monkeypatch.setattr(
            sensor_module.dt_util, "now", lambda: datetime(2025, 3, 17, 13, 0, tzinfo=UTC)
        )

        assert sensor._compute_next_change() == (
            "opens_at",
            datetime(2025, 3, 17, 15, 0, tzinfo=UTC),
        )

    def test_no_opening_found(self, monkeypatch):
        sensor = self._sensor(
            [{"giornoSettimanaId": weekday, "flagChiusura": True} for weekday in range(1, 8)]
        )
        monkeypatch.setattr(
            sensor_module.dt_util, "now", lambda: datetime(2025, 3, 17, 13, 0, tzinfo=UTC)
        )

        assert sensor._compute_next_change() == ("no_opening", None)

    def test_overnight_today_closes_tomorrow(self, monkeypatch):
        timezone = ZoneInfo("Europe/Rome")
        sensor = self._sensor(
            [
                {
                    "giornoSettimanaId": 1,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "22:00",
                    "oraChiusuraOrarioContinuato": "02:00",
                }
            ]
        )
        now = datetime(2025, 3, 17, 23, 0, tzinfo=timezone)
        monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)

        assert sensor._compute_next_change() == (
            "closes_at",
            datetime(2025, 3, 18, 2, 0, tzinfo=timezone),
        )

    def test_overnight_yesterday_closes_today(self, monkeypatch):
        timezone = ZoneInfo("Europe/Rome")
        sensor = self._sensor(
            [
                {
                    "giornoSettimanaId": 1,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "22:00",
                    "oraChiusuraOrarioContinuato": "02:00",
                }
            ]
        )
        now = datetime(2025, 3, 18, 1, 0, tzinfo=timezone)
        monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)

        assert sensor._compute_next_change() == (
            "closes_at",
            datetime(2025, 3, 18, 2, 0, tzinfo=timezone),
        )

    def test_finds_next_opening_exactly_seven_days_away(self, monkeypatch):
        sensor = self._sensor(
            [
                {
                    "giornoSettimanaId": 1,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "08:00",
                    "oraChiusuraOrarioContinuato": "09:00",
                }
            ]
        )
        now = datetime(2025, 3, 17, 9, 0, tzinfo=UTC)
        monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)

        assert sensor._compute_next_change() == (
            "opens_at",
            now + timedelta(days=7, hours=-1),
        )

    def test_future_h24_opens_at_local_midnight(self, monkeypatch):
        timezone = ZoneInfo("Europe/Rome")
        sensor = self._sensor(
            [
                {"giornoSettimanaId": 1, "flagChiusura": True},
                {"giornoSettimanaId": 2, "flagH24": True},
            ]
        )
        now = datetime(2025, 3, 17, 20, 0, tzinfo=timezone)
        monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)

        assert sensor._compute_next_change() == (
            "opens_at",
            datetime(2025, 3, 18, 0, 0, tzinfo=timezone),
        )


def test_next_change_reports_closing_on_day_plus_7():
    sensor = StationNextChangeSensor.__new__(StationNextChangeSensor)
    sensor.coordinator = SimpleNamespace(
        data={
            "opening_hours": [{"giornoSettimanaId": day, "flagH24": True} for day in range(1, 8)]
            + [
                {
                    "giornoSettimanaId": 8,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "00:00",
                    "oraChiusuraOrarioContinuato": "12:00",
                }
            ]
        }
    )
    # 2025-05-26 08:00 -> 2025-06-02 (day +7) is Republic Day (Italian holiday) closing at 12:00
    now = datetime(2025, 5, 26, 8, 0, tzinfo=UTC)
    change_type, change_time = sensor._compute_next_change(now)
    assert change_type == "closes_at"
    assert change_time == datetime(2025, 6, 2, 12, 0, tzinfo=UTC)


def test_fuel_sensor_becomes_unavailable_without_fuel_or_after_failed_refresh():
    coordinator = SimpleNamespace(
        data=_sample_station_data(),
        hass=SimpleNamespace(),
        last_update_success=True,
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"}, options={})
    sensor = OsservaprezziStationSensor(coordinator, entry, "gasolio_self")

    assert sensor.available is True
    coordinator.data["fuels"].pop("gasolio_self")
    assert sensor.available is False

    coordinator.data["fuels"]["gasolio_self"] = {"price": 1.85}
    coordinator.last_update_success = False
    assert sensor.available is False


def test_fuel_sensor_caches_history_per_fuel_payload(monkeypatch):
    data = _sample_station_data()
    fuel = data["fuels"]["gasolio_self"]
    fuel["price_history"] = [
        {"date": "2026-06-01", "price": 1.701},
        {"date": "2026-05-26", "price": 1.799},
    ]
    coordinator = SimpleNamespace(data=data)
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345", "price_stale_hours": 24})
    sensor = OsservaprezziStationSensor(coordinator, entry, "gasolio_self")

    compute_history = sensor_module.price_history_metadata
    history_calls = []

    def track_history(price, history, days=30):
        history_calls.append(price)
        return compute_history(price, history, days)

    monkeypatch.setattr(sensor_module, "price_history_metadata", track_history)
    monkeypatch.setattr(sensor_module.dt_util, "parse_datetime", datetime.fromisoformat)
    now = datetime(2026, 6, 1, 10, tzinfo=UTC)
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)

    first = sensor.extra_state_attributes
    assert first["min_30d"] == 1.701
    assert first["max_30d"] == 1.799
    assert first["avg_30d"] == 1.75
    assert first["vs_avg_30d_pct"] == -2.8
    assert first["is_30d_low"] is True
    assert first["history_days"] == 2
    assert first["avg_7d"] == 1.75
    assert first["price_is_stale"] is False
    assert first["price_delta_pct"] == round((1.701 / fuel["previous_price"] - 1) * 100, 2)

    first["min_30d"] = 0
    assert sensor.extra_state_attributes["min_30d"] == 1.701
    assert history_calls == [1.701]
    now += timedelta(days=2)
    second = sensor.extra_state_attributes
    assert second["min_30d"] == 1.701
    assert second["price_is_stale"] is True
    assert second["avg_7d"] == 1.701
    assert history_calls == [1.701, 1.701]

    coordinator.data = {
        **data,
        "fuels": {"gasolio_self": {**fuel, "price": 1.65, "price_history": [{"price": 1.65}]}},
    }
    assert sensor.extra_state_attributes["min_30d"] == 1.65
    assert history_calls == [1.701, 1.701, 1.65]


def test_fuel_sensor_stale_timer_lifecycle(monkeypatch):
    scheduled = []
    unsubs = []
    writes = []

    def fake_track_point(hass, cb, point):
        scheduled.append((cb, point))
        return lambda: unsubs.append(point)

    monkeypatch.setattr(sensor_module, "async_track_point_in_utc_time", fake_track_point)
    monkeypatch.setattr(
        sensor_module.dt_util,
        "parse_datetime",
        lambda val: datetime.fromisoformat(val) if isinstance(val, str) else None,
    )
    monkeypatch.setattr(sensor_module.dt_util, "as_utc", lambda dt: dt.astimezone(UTC))
    now_utc = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: now_utc)
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now_utc)

    coordinator = SimpleNamespace(
        data=_sample_station_data(), hass="hass", last_update_success=True
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345", "price_stale_hours": 24})
    sensor = OsservaprezziStationSensor(coordinator, entry, "gasolio_self")
    sensor.async_write_ha_state = lambda: writes.append(
        sensor.extra_state_attributes["price_is_stale"]
    )

    # Add arms a one-shot timer for the first stale minute.
    asyncio.run(sensor.async_added_to_hass())
    assert len(scheduled) == 1

    # Unchanged coordinator update keeps the existing timer without churn.
    sensor._handle_coordinator_update()
    assert len(unsubs) == 0
    assert len(scheduled) == 1

    # Updated price timestamp cancels previous timer and schedules the new deadline.
    coordinator.data["fuels"]["gasolio_self"]["last_update"] = "2026-06-01T07:00:00+00:00"
    sensor._handle_coordinator_update()
    assert len(unsubs) == 1
    assert len(scheduled) == 2

    # Firing the scheduled callback publishes stale state without a refresh.
    stale_tick, now_utc = scheduled[1]
    stale_tick(now_utc)
    assert sensor._stale_listener is None
    assert writes == [True]
    assert now_utc == datetime(2026, 6, 2, 7, 1, tzinfo=UTC)

    # Removing with an active listener unsubscribes it.
    now_utc -= timedelta(minutes=1)
    sensor._schedule_stale()
    assert sensor._stale_listener is not None
    asyncio.run(sensor.async_will_remove_from_hass())
    assert sensor._stale_listener is None
    assert len(unsubs) == 2


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"tracked_fuels": [" GASOLIO ", " gpl e5 ", "   "]}, {"gasolio_self", "GPL_E5_self"}),
        ({"tracked_service_modes": ["SERVITO"]}, {"benzina_servito"}),
        ({"tracked_fuels": ["benzina"], "tracked_service_modes": ["self"]}, set()),
    ],
)
def test_setup_filters_fuel_sensors(options, expected):
    data = _sample_station_data()
    data["fuels"]["GPL_E5_self"] = {"price": 1.0}
    coordinator = SimpleNamespace(
        data=data, hass=SimpleNamespace(), async_add_listener=lambda listener: lambda: None
    )
    entry = SimpleNamespace(
        entry_id="entry_1",
        data={CONF_STATION_ID: "12345", **options},
        options=options,
        async_on_unload=lambda unsubscribe: None,
    )
    coordinator.config_entry = entry
    coordinator.subentry = entry
    coordinator.station_id = entry.data[CONF_STATION_ID]
    entry.runtime_data = OsservaprezziRuntimeData(
        stations={"subentry": SimpleNamespace(coordinator=coordinator)}
    )
    hass = SimpleNamespace(data={DOMAIN: {"entry_1": {"coordinator": coordinator}}})
    entities = []
    asyncio.run(async_setup_entry(hass, entry, lambda added, **kwargs: entities.extend(added)))
    assert {
        entity._fuel_key for entity in entities if isinstance(entity, OsservaprezziStationSensor)
    } == expected


def _market_state(coordinators, **options):
    for coordinator in coordinators:
        coordinator.config_entry = SimpleNamespace(options={})
    return sensor_module.MarketSummaryState(
        SimpleNamespace(), coordinators, SimpleNamespace(options=options), lambda entities: None
    )


@pytest.mark.parametrize(("station_id", "expected_id"), [(2, "2"), (None, None)])
def test_market_summary_prices_across_stations(monkeypatch, station_id, expected_id):
    monkeypatch.setattr(sensor_module.dt_util, "parse_datetime", lambda value: None)
    coordinators = [
        SimpleNamespace(
            data={
                "station_info": {
                    "id": raw_id,
                    "name": name,
                    "brand": "brand",
                    "address": "Via Roma",
                    "latitude": 41.9,
                    "longitude": 12.5,
                    "municipality": "Roma",
                },
                "fuels": {"benzina_self": {"price": price, "last_update": "today"}},
                "opening_hours": [
                    {"giornoSettimanaId": day, "flagH24": True} for day in range(1, 8)
                ],
            },
            subentry=SimpleNamespace(data={}, subentry_id=f"subentry_{name}"),
        )
        for raw_id, name, price in (("1", "one", 1.8), (station_id, "two", 1.6))
    ]
    state = _market_state(coordinators)
    state.refresh()
    cheapest, average = state.entities["benzina"]
    assert cheapest.native_value == 1.6
    assert cheapest.extra_state_attributes == {
        "station_id": expected_id,
        "station_name": "two",
        "brand": "brand",
        "service_mode": "self",
        "stations_compared": 2,
        "last_update": "today",
        "subentry_id": "subentry_two",
        "station_address": "Via Roma",
        "latitude": 41.9,
        "longitude": 12.5,
        "municipality": "Roma",
        "is_open": True,
        "osservaprezzi_url": (
            f"https://carburanti.mise.gov.it/ospzSearch/dettaglio/{expected_id}"
            if expected_id
            else None
        ),
        "second_cheapest_price": 1.8,
        "savings_vs_average": 0.1,
    }
    assert average.native_value == 1.7
    assert average.extra_state_attributes == {
        "stations_compared": 2,
        "min_price": 1.6,
        "max_price": 1.8,
        "median_price": 1.7,
        "price_spread": 0.2,
        "stale_excluded_count": 0,
    }


@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        ([], {"benzina", "gasolio", "gpl", "metano"}),
        (["Blue Diesel", "Bio Ss"], {"blue_diesel", "bio_ss"}),
    ],
)
def test_market_summary_discovers_selected_fuels(selected, expected):
    station = SimpleNamespace(
        data={
            "fuels": {
                f"{fuel}_self": {"price": 1.2}
                for fuel in (
                    "Benzina",
                    "Gasolio",
                    "GPL",
                    "Metano",
                    "Blue_Diesel",
                    "Bio ß",
                )
            }
        }
    )
    state = _market_state([station], market_summary_fuels=selected)
    state.refresh()
    assert set(state.entities) == expected
    assert all(entity.native_value == 1.2 for pair in state.entities.values() for entity in pair)


def test_market_summary_does_not_discover_non_finite_prices():
    station = SimpleNamespace(data={"fuels": {"GPL_self": {"price": float("nan")}}})
    state = _market_state([station], market_summary_fuels=[], market_summary_service_mode="self")

    state.refresh()

    assert not state.entities


def test_market_summary_creates_selected_fuels_without_prices():
    station = SimpleNamespace(data=None)
    state = _market_state([station], market_summary_fuels=["Benzina", " HVO ", "---", "   "])
    state.refresh()

    assert set(state.entities) == {"benzina", "hvo"}
    for pair in state.entities.values():
        assert all(not entity.available and entity.native_value is None for entity in pair)


def test_market_summary_ignores_invalid_prices():
    valid = SimpleNamespace(data={"fuels": {"benzina_self": {"price": 1.5}}})
    invalid = SimpleNamespace(
        data={
            "fuels": {
                "bad": {},
                "benzina_self": {"price": None},
                "benzina_servito": {"price": float("nan")},
                "benzina_x": {"price": True},
                "benzina_SERVED": {"price": -1},
                "gasolio_self": {"price": 1},
                "benzina_z": "bad",
                1: {},
            }
        }
    )
    state = _market_state([valid, invalid], market_summary_fuels=["Benzina"])
    state.refresh()
    sensor, _ = state.entities["benzina"]
    assert set(state.entities) == {"benzina"}
    assert sensor.native_value == 1.5
    valid.data = {"fuels": []}
    assert sensor.native_value == 1.5  # Read the published snapshot until refresh.
    state.refresh()
    assert sensor.native_value is None
    valid.data = None
    state.refresh()
    assert sensor.native_value is None


def test_market_summary_price_unit_uses_fuel_name():
    state = _market_state([])
    sensor = sensor_module.OsservaprezziAverageFuelSensor(state, "l_gnc", "L-GNC")
    assert sensor._attr_native_unit_of_measurement == "€/kg"


def test_market_summary_service_modes_and_expiry(monkeypatch):
    now = datetime(2026, 11, 1, 12, tzinfo=UTC)
    schedules = []
    cancelled = []

    def track(hass, refresh, deadline):
        schedules.append((refresh, deadline))
        return lambda: cancelled.append(deadline)

    from custom_components.osservaprezzi_carburanti import market_summary as market_summary_module

    monkeypatch.setattr(market_summary_module, "async_track_point_in_utc_time", track)
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(sensor_module.dt_util, "as_utc", lambda value: value)
    monkeypatch.setattr(sensor_module.dt_util, "parse_datetime", datetime.fromisoformat)
    old = (now - timedelta(hours=7)).isoformat()
    fresh = (now - timedelta(hours=1)).isoformat()
    first = SimpleNamespace(
        data={
            "fuels": {
                "Benzina_servito": {"price": 1.2, "last_update": old},
                "Benzina_served": {"price": 1.8, "last_update": fresh},
                "Benzina_self": {"price": 1.1, "last_update": fresh},
                "GPL_served": {"price": 0.8, "last_update": old},
            }
        }
    )
    second = SimpleNamespace(
        data={
            "fuels": {
                "Benzina_servito": {"price": 1.6, "last_update": old},
            }
        }
    )
    market = _market_state(
        [first, second],
        market_summary_service_mode="served",
        market_summary_exclude_stale=True,
    )
    first.config_entry.options["price_stale_hours"] = 6
    market.refresh()
    cheapest, average = market.entities["benzina"]
    assert cheapest.native_value == 1.6
    assert cheapest.extra_state_attributes["service_mode"] == "served"
    assert average.native_value == 1.7
    assert average.extra_state_attributes["stations_compared"] == 2
    assert average.extra_state_attributes["stale_excluded_count"] == 1
    assert market.entities["gpl"][1].extra_state_attributes["stale_excluded_count"] == 1
    assert set(market.entities) == {"benzina", "gpl"}
    assert all(not entity.available for entity in market.entities["gpl"])
    deadline = now + timedelta(hours=5, minutes=1)
    assert schedules[-1][1] == deadline
    market.refresh()
    assert cancelled == [deadline]
    refresh, now = schedules[-1]
    refresh(now)
    assert cheapest.native_value == 1.6
    assert average.native_value == 1.6
    assert average.extra_state_attributes["stale_excluded_count"] == 2
    assert cheapest.extra_state_attributes["second_cheapest_price"] is None
    market.cancel_expiry()
    assert cancelled[-1] == schedules[-1][1]

    unfiltered = _market_state([first, second], market_summary_exclude_stale=False)
    unfiltered.refresh()
    assert unfiltered.entities["benzina"][0].native_value == 1.1
    assert unfiltered.entities["benzina"][1].native_value == 1.35

    tied = SimpleNamespace(
        data={
            "fuels": {
                "Benzina_self": {"price": 1.5, "last_update": fresh},
                "Benzina_servito": {"price": 1.5, "last_update": fresh},
            }
        }
    )
    tied_market = _market_state([tied], market_summary_exclude_stale=False)
    tied_market.refresh()
    assert tied_market.entities["benzina"][0].extra_state_attributes["service_mode"] == "self"


def test_market_summary_coalesces_updates_and_cancels_pending_refresh():
    coordinator = SimpleNamespace(data={"fuels": {"Benzina_self": {"price": 1.8}}})
    market = _market_state([coordinator], market_summary_exclude_stale=False)

    async def exercise():
        market.hass.loop = asyncio.get_running_loop()
        market.refresh()
        pending = market._pending_refresh
        assert pending is not None
        coordinator.data["fuels"]["Benzina_self"]["price"] = 1.9
        market.refresh()
        assert market._pending_refresh is pending
        assert not market.summaries

        await asyncio.sleep(0)
        cheapest, _ = market.entities["benzina"]
        assert cheapest.native_value == 1.9
        coordinator.data["fuels"]["Benzina_self"]["price"] = 2.0
        market.refresh()
        market.async_stop()
        await asyncio.sleep(0)
        assert cheapest.native_value == 1.9

    asyncio.run(exercise())


def test_market_summary_tie_prefers_newest_then_station_id(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "parse_datetime", datetime.fromisoformat)
    slower = SimpleNamespace(
        data={
            "station_info": {"id": "1", "name": "A", "brand": "B"},
            "fuels": {"benzina_self": {"price": 1.5, "last_update": "2026-06-01T08:00:00+00:00"}},
        }
    )
    faster = SimpleNamespace(
        data={
            "station_info": {"id": "2", "name": "B", "brand": "B"},
            "fuels": {"benzina_self": {"price": 1.5, "last_update": "2026-06-01T09:00:00+00:00"}},
        }
    )
    state = _market_state([slower, faster])
    state.refresh()
    assert state.entities["benzina"][0].extra_state_attributes["station_id"] == "2"

    undated = SimpleNamespace(
        data={
            "station_info": {"id": "1", "name": "A", "brand": "B"},
            "fuels": {"benzina_self": {"price": 1.5, "last_update": None}},
        }
    )
    undated_too = SimpleNamespace(
        data={
            "station_info": {"id": "2", "name": "B", "brand": "B"},
            "fuels": {"benzina_self": {"price": 1.5, "last_update": None}},
        }
    )
    state = _market_state([undated_too, undated])
    state.refresh()
    assert state.entities["benzina"][0].extra_state_attributes["station_id"] == "1"


def test_market_summary_only_open_keeps_currently_open_stations(monkeypatch):
    now = datetime(2026, 6, 1, 10, tzinfo=UTC)
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)
    open_station = SimpleNamespace(
        config_entry=SimpleNamespace(options={}),
        subentry=SimpleNamespace(data={}),
        station_id="1",
        data={
            "station_info": {"id": "1", "name": "Open", "brand": "B"},
            "opening_hours": [{"giornoSettimanaId": 1, "flagH24": True}],
            "fuels": {"benzina_self": {"price": 1.5}},
        },
    )
    closed_station = SimpleNamespace(
        config_entry=SimpleNamespace(options={}),
        subentry=SimpleNamespace(data={}),
        station_id="2",
        data={
            "station_info": {"id": "2", "name": "Closed", "brand": "B"},
            "opening_hours": [
                {"giornoSettimanaId": 1, "oraApertura": "01:00", "oraChiusura": "02:00"}
            ],
            "fuels": {"benzina_self": {"price": 1.2}},
        },
    )
    state = _market_state([open_station, closed_station], market_summary_only_open=True)
    state.refresh()
    assert state.entities["benzina"][0].native_value == 1.5


def test_market_summary_station_type_filter(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "parse_datetime", lambda value: None)
    stradale = SimpleNamespace(
        data={
            "station_info": {"id": "1", "name": "A", "brand": "B", "station_type": "Stradale"},
            "fuels": {"benzina_self": {"price": 1.5}},
        }
    )
    ferroviale = SimpleNamespace(
        data={
            "station_info": {"id": "2", "name": "B", "brand": "B", "station_type": "Ferroviale"},
            "fuels": {"benzina_self": {"price": 1.2}},
        }
    )
    state = _market_state([stradale, ferroviale], market_summary_station_type="stradale")
    state.refresh()
    assert state.entities["benzina"][0].native_value == 1.5


def test_market_summary_area_and_label_filters(monkeypatch):
    class _FakeDeviceRegistry:
        def __init__(self, devices):
            self._devices = devices

        def async_get_device(self, identifiers):
            ((_domain, station_id),) = identifiers
            return self._devices.get(station_id)

    devices = {
        "1": SimpleNamespace(area_id="garage", labels={"preferred"}),
        "2": SimpleNamespace(area_id=None, labels=set()),
    }
    from custom_components.osservaprezzi_carburanti import market_summary as market_summary_module

    monkeypatch.setattr(
        market_summary_module.dr, "async_get", lambda hass: _FakeDeviceRegistry(devices)
    )
    first = SimpleNamespace(
        config_entry=SimpleNamespace(options={}),
        subentry=SimpleNamespace(data={}),
        station_id="1",
        data={
            "station_info": {"id": "1", "name": "A", "brand": "B"},
            "fuels": {"benzina_self": {"price": 1.5}},
        },
    )
    second = SimpleNamespace(
        config_entry=SimpleNamespace(options={}),
        subentry=SimpleNamespace(data={}),
        station_id="2",
        data={
            "station_info": {"id": "2", "name": "B", "brand": "B"},
            "fuels": {"benzina_self": {"price": 1.2}},
        },
    )

    state = _market_state([first, second], market_summary_areas=["garage"])
    state.refresh()
    assert state.entities["benzina"][0].native_value == 1.5

    state = _market_state([first, second], market_summary_labels=["preferred"])
    state.refresh()
    assert state.entities["benzina"][0].native_value == 1.5

    state = _market_state([first, second], market_summary_areas=["cellar"])
    state.refresh()
    assert "benzina" not in state.entities


def test_schedule_placeholder_zero_times_invalid_dot_holiday_fallback_and_dst():
    from zoneinfo import ZoneInfo

    from custom_components.osservaprezzi_carburanti.schedule import (
        _parse_time,
        find_schedule_for_day,
        is_station_open,
        schedule_intervals_for_date,
    )

    # 24.30 is invalid, while 00:00-00:00 placeholder must not become H24.
    assert _parse_time("24.30") is None
    morning_only = {
        "giornoSettimanaId": 1,
        "oraAperturaMattina": "08:00",
        "oraChiusuraMattina": "13:00",
        "oraAperturaPomeriggio": "00:00",
        "oraChiusuraPomeriggio": "00:00",
    }
    intervals = schedule_intervals_for_date(morning_only, date(2026, 6, 1), UTC)
    assert len(intervals) == 1
    assert intervals[0] == (
        datetime(2026, 6, 1, 8, 0, tzinfo=UTC),
        datetime(2026, 6, 1, 13, 0, tzinfo=UTC),
    )

    # Explicit 00:00-24:00 still represents a full 24h window.
    explicit_h24 = {
        "giornoSettimanaId": 1,
        "flagOrarioContinuato": True,
        "oraAperturaOrarioContinuato": "00:00",
        "oraChiusuraOrarioContinuato": "24:00",
    }
    assert len(schedule_intervals_for_date(explicit_h24, date(2026, 6, 1), UTC)) == 1

    # Empty holiday row (all null times, not closed, not H24) falls back to Sunday.
    sunday = {"giornoSettimanaId": 7, "flagH24": True}
    empty_holiday = {"giornoSettimanaId": 8, "flagChiusura": False, "flagNonComunicato": False}
    assert find_schedule_for_day([sunday, empty_holiday], 1, date(2026, 1, 1)) is sunday
    assert find_schedule_for_day([sunday], 1, date(2026, 1, 1)) is sunday

    # Autumn DST fold: overnight 22:00 -> 02:30 closes at 02:30 CEST (fold=0), so 02:15 CET (fold=1) is closed.
    rome = ZoneInfo("Europe/Rome")
    overnight = [
        {
            "giornoSettimanaId": 6,
            "flagOrarioContinuato": True,
            "oraAperturaOrarioContinuato": "22:00",
            "oraChiusuraOrarioContinuato": "02:30",
        }
    ]
    assert is_station_open(overnight, datetime(2026, 10, 25, 2, 15, tzinfo=rome, fold=0)) is True
    assert is_station_open(overnight, datetime(2026, 10, 25, 2, 15, tzinfo=rome, fold=1)) is False


def test_market_summary_custom_holidays_exclude_suspect_and_self_h24(monkeypatch):
    from custom_components.osservaprezzi_carburanti import market_summary as ms_module

    now = datetime(2026, 6, 29, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(ms_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(ms_module.dt_util, "as_utc", lambda dt: dt.astimezone(UTC))
    monkeypatch.setattr(
        ms_module, "async_track_point_in_utc_time", lambda hass, cb, when: lambda: None
    )

    # Closed on custom holiday 06-29 (holiday row has flagChiusura + flagSelf -> self H24).
    station = SimpleNamespace(
        config_entry=SimpleNamespace(options={"custom_holidays": ["06-29"]}),
        subentry=SimpleNamespace(data={}, subentry_id="sub1"),
        station_id="1",
        data={
            "station_info": {"id": "1", "name": "Roma Self", "brand": "Pompe Bianche"},
            "opening_hours": [
                {"giornoSettimanaId": 1, "flagH24": True},
                {"giornoSettimanaId": 8, "flagChiusura": True, "flagSelf": True},
            ],
            "fuels": {
                "Benzina_self": {"price": 1.80},
                "Benzina_servito": {"price": 1.70},
            },
        },
    )
    suspect_station = SimpleNamespace(
        config_entry=SimpleNamespace(options={}),
        subentry=SimpleNamespace(data={}, subentry_id="sub2"),
        station_id="2",
        data={
            "station_info": {"id": "2", "name": "Typo", "brand": "Eni"},
            "opening_hours": [{"giornoSettimanaId": 1, "flagH24": True}],
            "fuels": {"Benzina_self": {"price": 0.18}},
        },
    )
    state = _market_state(
        [station, suspect_station],
        market_summary_only_open=True,
        market_summary_exclude_suspect=True,
    )
    station.config_entry.options["custom_holidays"] = ["06-29"]
    state.refresh()
    cheapest = state.entities["benzina"][0]
    # Suspect 0.18 excluded; served 1.70 excluded because staffed closed on custom holiday; self H24 included!
    assert cheapest.native_value == 1.80
    assert cheapest.extra_state_attributes["service_mode"] == "self"
    assert cheapest.extra_state_attributes["is_open"] is False


def test_fuel_sensor_hides_zero_price_and_rearms_early_stale_tick(monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        sensor_module,
        "async_track_point_in_utc_time",
        lambda hass, cb, when: scheduled.append((cb, when)) or (lambda: None),
    )
    monkeypatch.setattr(
        sensor_module.dt_util, "parse_datetime", lambda v: datetime.fromisoformat(v) if v else None
    )
    monkeypatch.setattr(sensor_module.dt_util, "as_utc", lambda dt: dt.astimezone(UTC))
    now_utc = datetime(2026, 6, 2, 6, 0, 59, tzinfo=UTC)
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: now_utc)
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now_utc)

    coordinator = SimpleNamespace(
        data={
            "station_info": {"id": "12345"},
            "fuels": {"benzina_self": {"price": 0.0, "last_update": "2026-06-01T06:00:00+00:00"}},
        },
        hass="hass",
        last_update_success=True,
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345", "price_stale_hours": 24})
    sensor = OsservaprezziStationSensor(coordinator, entry, "benzina_self")
    writes = []
    sensor.async_write_ha_state = lambda: writes.append(True)

    assert sensor.native_value is None
    # Firing 1s before deadline re-arms timer instead of dropping it.
    sensor._stale_tick(now_utc)
    assert writes == []
    assert len(scheduled) == 1


def test_next_change_arms_midnight_rollover_when_holiday_is_not_h24():
    coordinator = SimpleNamespace(
        data={
            "opening_hours": [{"giornoSettimanaId": d, "flagH24": True} for d in range(1, 8)]
            + [{"giornoSettimanaId": 8, "flagChiusura": True}]
        },
        hass="hass",
        last_update_success=True,
    )
    entry = SimpleNamespace(data={CONF_STATION_ID: "12345"})
    sensor = StationNextChangeSensor(coordinator, entry)
    now = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    sensor._refresh_next_change(now)
    assert sensor._next_change == ("always_open", None)
    assert sensor._next_transition_time(now) == datetime(2026, 6, 11, 0, 0, tzinfo=UTC)
