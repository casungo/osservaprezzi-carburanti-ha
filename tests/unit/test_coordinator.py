"""Tests for coordinator retry helpers."""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, call
from zoneinfo import ZoneInfo

import aiohttp
import pytest

sys.path.insert(0, ".")

from homeassistant.config_entries import ConfigSubentry

from custom_components.osservaprezzi_carburanti import api
from custom_components.osservaprezzi_carburanti import coordinator as coordinator_module
from custom_components.osservaprezzi_carburanti.api import InvalidStationPayloadError
from custom_components.osservaprezzi_carburanti.const import (
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
)
from custom_components.osservaprezzi_carburanti.coordinator import (
    CarburantiDataUpdateCoordinator,
)


def _make_coordinator() -> CarburantiDataUpdateCoordinator:
    """Create a coordinator instance without invoking Home Assistant base classes."""
    coordinator = object.__new__(CarburantiDataUpdateCoordinator)
    coordinator._manual_refresh_wakeup = asyncio.Event()
    coordinator.hass = MagicMock()
    coordinator.config_entry = MagicMock(options={})
    coordinator.subentry = MagicMock(data={CONF_STATION_ID: "123"}, subentry_id="station-123")
    coordinator.station_id = "123"
    coordinator.csv_manager = MagicMock()
    coordinator.data = None
    coordinator.last_refresh_from_cache = False
    coordinator._in_outage_fallback = False
    coordinator._store = MagicMock()
    coordinator._store.async_save = AsyncMock()
    coordinator._store.async_load = AsyncMock(return_value=None)
    return coordinator


@pytest.fixture(autouse=True)
def real_datetime_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace mocked Home Assistant datetime helpers with deterministic functions."""

    def parse_datetime(value: str) -> datetime | None:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    monkeypatch.setattr(coordinator_module.dt_util, "parse_datetime", parse_datetime)
    monkeypatch.setattr(
        coordinator_module.dt_util,
        "now",
        lambda: datetime(2025, 3, 1, 12, 0, tzinfo=UTC),
    )


def _make_response_error(
    status: int,
    headers: dict[str, str] | None = None,
) -> aiohttp.ClientResponseError:
    """Create a minimal response error for tests."""
    return aiohttp.ClientResponseError(
        request_info=cast(Any, SimpleNamespace(real_url="https://example.test")),
        history=(),
        status=status,
        message="test",
        headers=cast(Any, headers),
    )


class TestRetryDelay:
    def test_uses_default_for_429_without_headers(self) -> None:
        err = _make_response_error(429)
        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 60) == 60

    def test_ignores_retry_after_on_other_statuses(self) -> None:
        err = _make_response_error(503, {"Retry-After": "15"})
        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 60) == 60

    def test_uses_retry_after_header(self) -> None:
        err = _make_response_error(429, {"Retry-After": "15"})
        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 30) == 15

    def test_ignores_invalid_retry_after_header(self) -> None:
        err = _make_response_error(429, {"Retry-After": "invalid"})
        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 30) == 30

    def test_ignores_non_positive_retry_after_header(self) -> None:
        err = _make_response_error(429, {"Retry-After": "0"})
        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 30) == 30

    def test_uses_default_when_retry_after_header_is_missing(self) -> None:
        err = _make_response_error(429, {"X-RateLimit-Remaining": "0"})

        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 30) == 30


class TestTransientErrors:
    def test_timeout_is_transient(self) -> None:
        assert CarburantiDataUpdateCoordinator._is_transient_error(TimeoutError()) is True

    def test_404_is_not_transient(self) -> None:
        assert (
            CarburantiDataUpdateCoordinator._is_transient_error(_make_response_error(404)) is False
        )

    def test_429_is_transient(self) -> None:
        assert (
            CarburantiDataUpdateCoordinator._is_transient_error(_make_response_error(429)) is True
        )

    def test_client_error_is_transient(self) -> None:
        assert CarburantiDataUpdateCoordinator._is_transient_error(aiohttp.ClientError()) is True

    def test_none_is_not_transient(self) -> None:
        assert CarburantiDataUpdateCoordinator._is_transient_error(None) is False


class TestStationProcessing:
    def test_get_station_coordinates_from_csv(self) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.get_station_by_id.return_value = {
            "latitude": "45.1",
            "longitude": "9.2",
        }

        result = coordinator._get_station_coordinates("123")

        assert result == {"latitude": 45.1, "longitude": 9.2, "source": "csv"}

    @pytest.mark.parametrize(
        ("station_id", "csv_station"),
        [
            (None, {"latitude": "45.1", "longitude": "9.2"}),
            ("123", None),
            ("123", {"latitude": None, "longitude": "9.2"}),
            ("123", {"latitude": "45.1", "longitude": None}),
        ],
    )
    def test_get_station_coordinates_missing_data(
        self,
        station_id: str | None,
        csv_station: dict[str, Any] | None,
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.get_station_by_id.return_value = csv_station

        assert coordinator._get_station_coordinates(station_id) is None

    @pytest.mark.parametrize(
        ("latitude", "longitude"),
        [
            ("not-a-coordinate", "9.2"),
            ("NaN", "9.2"),
            ("45.1", "inf"),
            ("91", "9.2"),
            ("45.1", "181"),
        ],
    )
    def test_get_station_coordinates_rejects_invalid_csv_values(
        self, latitude: str, longitude: str
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.get_station_by_id.return_value = {
            "latitude": latitude,
            "longitude": longitude,
        }

        assert coordinator._get_station_coordinates("123") is None

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, None),
            ("2025-03-01T10:11:12.123456+00:00", "2025-03-01T10:11:12+00:00"),
            ("2025-03-01T10:11:12Z", "2025-03-01T10:11:12+00:00"),
            ("not-a-date", None),
        ],
    )
    def test_parse_iso_datetime(self, value: str | None, expected: str | None) -> None:
        coordinator = _make_coordinator()

        assert coordinator._parse_iso_datetime(value) == expected

    def test_parse_iso_datetime_assigns_home_assistant_timezone_to_naive_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        coordinator = _make_coordinator()
        local_timezone = ZoneInfo("Europe/Rome")
        monkeypatch.setattr(
            coordinator_module.dt_util,
            "get_default_time_zone",
            lambda: local_timezone,
        )
        assert coordinator._parse_iso_datetime("2025-01-15T10:11:12") == (
            "2025-01-15T10:11:12+01:00"
        )

    def test_process_station_data_preserves_price_change_metadata(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.get_station_by_id.return_value = None
        times = iter(datetime(2025, 3, day, 12, 0, tzinfo=UTC) for day in range(1, 5))
        monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: next(times))

        def payload(price: float, *, include_gasolio: bool = False) -> dict[str, Any]:
            fuels = [{"name": "Benzina", "isSelf": True, "price": price}]
            if include_gasolio:
                fuels.append({"name": "Gasolio", "isSelf": True, "price": 1.6})
            return {"id": 123, "fuels": fuels}

        coordinator.data = coordinator._process_station_data(payload(1.7))
        assert coordinator.data["fuels"]["Benzina_self"]["previous_price"] is None
        assert coordinator.data["fuels"]["Benzina_self"]["price_changed_at"] is None

        coordinator.data = coordinator._process_station_data(payload(1.8))
        changed_at = "2025-03-02T12:00:00+00:00"
        assert coordinator.data["fuels"]["Benzina_self"]["previous_price"] == 1.7
        assert coordinator.data["fuels"]["Benzina_self"]["price_changed_at"] == changed_at

        coordinator.data = coordinator._process_station_data(payload(1.8, include_gasolio=True))
        assert coordinator.data["fuels"]["Benzina_self"]["previous_price"] == 1.7
        assert coordinator.data["fuels"]["Benzina_self"]["price_changed_at"] == changed_at
        assert coordinator.data["fuels"]["Gasolio_self"]["previous_price"] is None
        assert coordinator.data["fuels"]["Gasolio_self"]["price_changed_at"] is None

        coordinator.data = coordinator._process_station_data(payload(1.9))
        assert coordinator.data["fuels"]["Benzina_self"] == {
            "price": 1.9,
            "last_update": None,
            "validity_date": None,
            "fuel_id": None,
            "is_self": True,
            "service_area_id": None,
            "previous_price": 1.8,
            "price_changed_at": "2025-03-04T12:00:00+00:00",
            "price_history": [
                {"date": f"2025-03-0{i}", "price": price}
                for i, price in enumerate((1.7, 1.8, 1.8, 1.9), 1)
            ],
        }

    def test_price_changed_event(self) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.get_station_by_id.return_value = None
        bus = coordinator.hass.bus
        bus.async_fire.reset_mock()

        def update(price: float) -> None:
            coordinator.data = coordinator._process_station_data(
                {
                    "id": 123,
                    "name": "Station",
                    "fuels": [{"name": "hvo", "isSelf": True, "price": price}],
                }
            )

        update(1.7)
        update(1.7)
        bus.async_fire.assert_not_called()
        update(1.8004)
        bus.async_fire.assert_called_once_with(
            coordinator_module.EVENT_PRICE_CHANGED,
            {
                "station_id": "123",
                "subentry_id": "station-123",
                "station_name": "Station",
                "fuel": "hvo",
                "fuel_name": "HVO",
                "fuel_key": "hvo_self",
                "unit": "€/L",
                "service_mode": "self",
                "old_price": 1.7,
                "new_price": 1.8004,
                "delta": 0.1,
                "direction": "up",
            },
        )
        bus.async_fire.reset_mock()
        update(1.6)
        assert bus.async_fire.call_args.args[1]["direction"] == "down"
        assert bus.async_fire.call_args.args[1]["delta"] == -0.2

    def test_price_changed_event_respects_station_tracking(self) -> None:
        coordinator = _make_coordinator()
        coordinator.config_entry.options = {
            CONF_TRACKED_FUELS: ["Gasolio"],
            CONF_TRACKED_SERVICE_MODES: ["SERVITO"],
        }
        coordinator.subentry.data = {
            CONF_STATION_ID: "123",
            CONF_TRACKED_FUELS: [" Benzina Speciale ", " Metano ", "   "],
        }
        fuels = [
            {"name": "Benzina_Speciale", "isSelf": False, "price": 1.7},
            {"name": "Benzina_Speciale", "isSelf": True, "price": 1.7},
            {"name": "Gasolio", "isSelf": False, "price": 1.7},
            {"name": "Metano", "isSelf": False, "price": 1.7},
        ]
        coordinator.data = coordinator._process_station_data({"id": 123, "fuels": fuels})
        for fuel in fuels:
            fuel["price"] = 1.6

        result = coordinator._process_station_data({"id": 123, "fuels": fuels})

        events = [call.args[1] for call in coordinator.hass.bus.async_fire.call_args_list]
        assert [(event["fuel"], event["service_mode"]) for event in events] == [
            ("Benzina_Speciale", "served"),
            ("Metano", "served"),
        ]
        assert result["fuels"]["Gasolio_servito"]["previous_price"] == 1.7
        assert result["fuels"]["Benzina_Speciale_self"]["previous_price"] == 1.7

    def test_process_station_data_enriches_station_and_fuels(self) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.get_station_by_id.return_value = {
            "latitude": "45.1",
            "longitude": "9.2",
            "operator": "Operator",
            "station_type": "stradale",
            "municipality": "Milano",
            "province": "MI",
        }
        coordinator.data = {
            "fuels": {
                "Benzina_self": {
                    "price": 1.7,
                    "previous_price": None,
                    "price_changed_at": None,
                }
            }
        }
        payload = {
            "id": 123,
            "name": "Station",
            "nomeImpianto": "Plant",
            "address": "Street",
            "brand": "Brand",
            "company": "Company",
            "phoneNumber": "123",
            "email": "a@example.test",
            "website": "https://example.test",
            "services": [{"name": "bar"}],
            "orariapertura": [{"giorno": "Lunedi"}],
            "fuels": [
                {
                    "name": "Benzina",
                    "isSelf": True,
                    "price": 1.8,
                    "insertDate": "2025-03-01T10:11:12Z",
                    "validityDate": "2025-03-02T00:00:00Z",
                    "fuelId": 1,
                    "serviceAreaId": 55,
                },
                {"price": 2.0},
            ],
        }

        result = coordinator._process_station_data(payload)

        assert result["station_info"] == {
            "id": "123",
            "name": "Station",
            "nomeImpianto": "Plant",
            "address": "Street",
            "brand": "Brand",
            "company": "Company",
            "phoneNumber": "123",
            "email": "a@example.test",
            "website": "https://example.test",
            "latitude": 45.1,
            "longitude": 9.2,
            "operator": "Operator",
            "station_type": "stradale",
            "municipality": "Milano",
            "province": "MI",
            "coordinate_source": "csv",
        }
        assert result["services"] == [{"name": "bar"}]
        assert result["opening_hours"] == [{"giorno": "Lunedi"}]
        assert result["fuels"]["Benzina_self"]["previous_price"] == 1.7
        assert result["fuels"]["Benzina_self"]["price_changed_at"] == result["last_update"]
        assert result["fuels"]["Benzina_self"]["last_update"] == "2025-03-01T10:11:12+00:00"
        assert result["fuels"]["Benzina_self"]["validity_date"] == "2025-03-02T00:00:00+00:00"
        assert result["fuels"]["Unknown_servito"]["price"] == 2.0


class TestCoordinatorUpdates:
    def test_constructor_uses_injected_csv_manager(self) -> None:
        csv_manager = MagicMock()
        hass = MagicMock()
        entry = MagicMock(unique_id=None, entry_id="entry_1")

        subentry = ConfigSubentry(
            data={CONF_STATION_ID: "123"}, title="Station", unique_id="123", subentry_type="station"
        )
        coordinator = CarburantiDataUpdateCoordinator(hass, entry, subentry, csv_manager)
        assert coordinator.subentry is subentry

        assert coordinator.config_entry is entry
        assert coordinator.csv_manager is csv_manager

    def test_async_restore_loads_a_persisted_payload(self) -> None:
        coordinator = _make_coordinator()
        cached = {
            "station_info": {"id": 123, "name": "Station"},
            "fuels": {},
            "services": [],
            "opening_hours": [],
            "last_update": "2025-03-01T12:00:00+00:00",
        }
        coordinator._store.async_load = AsyncMock(return_value=cached)

        asyncio.run(coordinator.async_restore())

        assert coordinator.data == cached
        assert coordinator.last_refresh_from_cache is False

    @pytest.mark.parametrize(
        "cached",
        [
            {
                "station_info": {"id": 456},
                "fuels": {},
                "services": [],
                "opening_hours": [],
                "last_update": "2025-03-01T12:00:00+00:00",
            },
            {
                "station_info": {"id": 123},
                "fuels": [],
                "services": [],
                "opening_hours": [],
                "last_update": "2025-03-01T12:00:00+00:00",
            },
            {
                "station_info": {"id": 123},
                "fuels": {"Benzina_self": "invalid"},
                "services": [],
                "opening_hours": [],
                "last_update": "2025-03-01T12:00:00+00:00",
            },
            {
                "station_info": {"id": 123},
                "fuels": {},
                "services": [],
                "opening_hours": [],
            },
        ],
    )
    def test_async_restore_rejects_wrong_station_or_invalid_structure(
        self, cached: dict[str, Any]
    ) -> None:
        coordinator = _make_coordinator()
        coordinator._store.async_load = AsyncMock(return_value=cached)

        asyncio.run(coordinator.async_restore())

        assert coordinator.data is None

    def test_async_restore_ignores_invalid_payload(self) -> None:
        coordinator = _make_coordinator()
        coordinator._store.async_load = AsyncMock(return_value=["invalid"])

        asyncio.run(coordinator.async_restore())

        assert coordinator.data is None

    def test_async_restore_ignores_storage_errors(self) -> None:
        coordinator = _make_coordinator()
        coordinator._store.async_load = AsyncMock(side_effect=OSError("offline"))

        asyncio.run(coordinator.async_restore())

        assert coordinator.data is None

    def test_async_update_data_initializes_csv_and_fetches_station(self, monkeypatch) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.is_data_available.return_value = False
        coordinator.csv_manager.async_initialize = AsyncMock(return_value=True)
        fetch = AsyncMock(return_value={"id": "123"})
        monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch)
        coordinator._process_station_data = MagicMock(return_value={"ok": True})

        result = asyncio.run(coordinator._async_update_data())

        assert result == {"ok": True}
        coordinator.csv_manager.async_initialize.assert_awaited_once_with(
            station_id=coordinator.station_id
        )
        fetch.assert_awaited_once()
        coordinator._store.async_save.assert_awaited_once_with({"ok": True})

    def test_async_update_data_continues_when_storage_save_fails(self) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.is_data_available.return_value = True
        coordinator._async_fetch_station_data = AsyncMock(return_value={"ok": True})
        coordinator._store.async_save = AsyncMock(side_effect=OSError("read-only"))

        assert asyncio.run(coordinator._async_update_data()) == {"ok": True}

    def test_async_update_data_continues_when_csv_initialization_fails(self, monkeypatch) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.is_data_available.return_value = False
        coordinator.csv_manager.async_initialize = AsyncMock(return_value=False)
        fetch = AsyncMock(return_value={"id": "123"})
        monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch)
        coordinator._process_station_data = MagicMock(return_value={"ok": True})

        assert asyncio.run(coordinator._async_update_data()) == {"ok": True}

    def test_async_fetch_station_data_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        coordinator = _make_coordinator()
        processed = {"station_info": {"id": "123"}}
        coordinator._process_station_data = MagicMock(return_value=processed)
        fetch_mock = AsyncMock(return_value={"id": "123"})
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
            fetch_mock,
        )

        result = asyncio.run(coordinator._async_fetch_station_data())

        assert result == processed
        assert coordinator.last_refresh_from_cache is False
        fetch_mock.assert_awaited_once_with(coordinator.hass, "123")
        coordinator._process_station_data.assert_called_once_with({"id": "123"})

    def test_async_fetch_station_data_404_raises_update_failed(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        coordinator = _make_coordinator()
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
            AsyncMock(side_effect=_make_response_error(404)),
        )
        monkeypatch.setattr(
            coordinator,
            "_async_wait_retry_delay",
            AsyncMock(),
        )

        with pytest.raises(Exception, match="not found"):
            asyncio.run(coordinator._async_fetch_station_data())

    def test_async_fetch_station_data_404_sets_station_not_found_without_retry(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.data = {"last": "known"}
        coordinator._in_outage_fallback = True
        error = _make_response_error(404)
        fetch_mock = AsyncMock(side_effect=error)
        retry_wait = AsyncMock(return_value=False)
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
            fetch_mock,
        )
        monkeypatch.setattr(
            coordinator,
            "_async_wait_retry_delay",
            retry_wait,
        )

        with pytest.raises(coordinator_module.UpdateFailed, match="not found") as raised:
            asyncio.run(coordinator._async_fetch_station_data())

        assert raised.value.__cause__ is error
        assert coordinator.station_not_found is True
        assert coordinator._in_outage_fallback is False
        assert coordinator.data == {"last": "known"}
        assert fetch_mock.await_count == 1
        retry_wait.assert_not_awaited()
        assert all(record.levelno < logging.WARNING for record in caplog.records)

    def test_station_not_found_resets_after_successful_fetch(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.station_not_found = True
        coordinator._process_station_data = MagicMock(return_value={"ok": True})
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
            AsyncMock(return_value={"id": "123"}),
        )

        assert asyncio.run(coordinator._async_fetch_station_data()) == {"ok": True}
        assert coordinator.station_not_found is False

    @pytest.mark.parametrize(
        "error", [_make_response_error(500), InvalidStationPayloadError("invalid id")]
    )
    def test_async_fetch_station_data_retries_response_error_then_succeeds(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        error: Exception,
    ) -> None:
        coordinator = _make_coordinator()
        coordinator._process_station_data = MagicMock(return_value={"ok": True})
        fetch_mock = AsyncMock(side_effect=[error, {"id": "123"}])
        retry_wait = AsyncMock(return_value=False)
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
            fetch_mock,
        )
        monkeypatch.setattr(
            coordinator,
            "_async_wait_retry_delay",
            retry_wait,
        )

        caplog.set_level(logging.DEBUG, logger=coordinator_module.__name__)
        assert asyncio.run(coordinator._async_fetch_station_data()) == {"ok": True}
        assert fetch_mock.await_count == 2
        retry_wait.assert_awaited_once_with(30)
        assert all(record.levelno < logging.WARNING for record in caplog.records)
        assert "retrying in 30s" in caplog.text
        assert str(error) in caplog.text

    def test_async_fetch_station_data_retries_then_keeps_last_data(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.data = {"last": "known"}
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
            AsyncMock(side_effect=aiohttp.ClientError("temporary")),
        )
        retry_wait = AsyncMock(return_value=False)
        monkeypatch.setattr(
            coordinator,
            "_async_wait_retry_delay",
            retry_wait,
        )

        result = asyncio.run(coordinator._async_fetch_station_data())

        assert result == {"last": "known"}
        assert result is coordinator.data
        assert coordinator.last_refresh_from_cache is True
        assert [call.args[0] for call in retry_wait.await_args_list] == [30, 60, 120]
        warnings = [record for record in caplog.records if record.levelno >= logging.WARNING]
        assert len(warnings) == 1
        assert warnings[0].levelno == logging.WARNING
        assert "Keeping last known data" in warnings[0].getMessage()

    def test_cache_fallback_logs_outage_and_recovery_transitions(self, monkeypatch, caplog):
        coordinator = _make_coordinator()
        coordinator.data = {"last": "known"}
        coordinator._fast_fail_next_refresh = True
        coordinator._process_station_data = MagicMock(return_value={"last": "live"})
        error = aiohttp.ClientError("temporary")
        monkeypatch.setattr(
            coordinator_module,
            "fetch_station_data",
            AsyncMock(side_effect=[error, error, {}, {}, error]),
        )
        caplog.set_level(logging.DEBUG, logger=coordinator_module.__name__)

        for from_cache in (True, True, False, False, True):
            payload = asyncio.run(coordinator._async_fetch_station_data())
            assert coordinator.last_refresh_from_cache is from_cache
            assert payload == {"last": "known" if from_cache else "live"}

        fallback = f"Keeping last known data for station {coordinator.station_id} after transient update failure: temporary"
        recovery = f"Recovered live price updates for station {coordinator.station_id}"
        assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
            (logging.WARNING, fallback),
            (logging.DEBUG, fallback),
            (logging.INFO, recovery),
            (logging.WARNING, fallback),
        ]

    def test_async_update_data_does_not_persist_identical_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.data = {
            "station_info": {"id": "123"},
            "fuels": {},
            "services": [],
            "opening_hours": [],
            "last_update": "2025-03-01T12:00:00+00:00",
        }
        coordinator.csv_manager.is_data_available.return_value = True
        coordinator._async_fetch_station_data = AsyncMock(return_value=coordinator.data)
        monkeypatch.setattr(coordinator, "last_refresh_from_cache", True)

        assert asyncio.run(coordinator._async_update_data()) is coordinator.data
        coordinator._store.async_save.assert_not_awaited()

    def test_invalid_payload_exhausts_retries_on_initial_refresh(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.is_data_available.return_value = True
        fetch_mock = AsyncMock(side_effect=InvalidStationPayloadError("invalid structure"))
        monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch_mock)
        monkeypatch.setattr(coordinator, "_async_wait_retry_delay", AsyncMock(return_value=False))

        with pytest.raises(Exception, match="Error fetching station data"):
            asyncio.run(coordinator._async_update_data())

        assert fetch_mock.await_count == len(coordinator_module.RETRY_DELAYS) + 1

    def test_invalid_payload_keeps_last_data_after_retries(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        coordinator = _make_coordinator()
        coordinator.data = {"last": "known"}
        coordinator.csv_manager.is_data_available.return_value = True
        fetch_mock = AsyncMock(side_effect=InvalidStationPayloadError("invalid structure"))
        monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch_mock)
        monkeypatch.setattr(coordinator, "_async_wait_retry_delay", AsyncMock(return_value=False))

        result = asyncio.run(coordinator._async_update_data())

        assert result == {"last": "known"}
        assert fetch_mock.await_count == len(coordinator_module.RETRY_DELAYS) + 1

    def test_async_fetch_station_data_exhausts_retries(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        coordinator = _make_coordinator()
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
            AsyncMock(side_effect=TimeoutError()),
        )
        retry_wait = AsyncMock(return_value=False)
        monkeypatch.setattr(
            coordinator,
            "_async_wait_retry_delay",
            retry_wait,
        )

        caplog.set_level(logging.DEBUG, logger=coordinator_module.__name__)
        with pytest.raises(coordinator_module.UpdateFailed, match="Error fetching station data"):
            asyncio.run(coordinator._async_fetch_station_data())
        assert [call.args[0] for call in retry_wait.await_args_list] == [30, 60, 120]
        assert all(record.levelno < logging.WARNING for record in caplog.records)

    def test_retry_after_accepts_http_date(self) -> None:
        err = _make_response_error(429, {"Retry-After": "Sat, 01 Mar 2025 12:00:20 GMT"})

        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 30) == 20

    def test_uses_default_for_expired_retry_after_http_date(self) -> None:
        err = _make_response_error(429, {"Retry-After": "Sat, 01 Mar 2025 11:59:59 GMT"})

        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 30) == 30

    @pytest.mark.parametrize("retry_after", ["nan", "inf", "-inf", "1e309"])
    def test_retry_after_rejects_nonfinite_values(self, retry_after: str) -> None:
        err = _make_response_error(429, {"Retry-After": retry_after})

        assert CarburantiDataUpdateCoordinator._get_retry_delay(err, 30) == 30

    def test_async_force_csv_update_propagates_success(self) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.async_update_csv_data = AsyncMock(return_value=True)

        assert asyncio.run(coordinator.async_force_csv_update()) is True
        coordinator.csv_manager.async_update_csv_data.assert_awaited_once_with(force_update=True)

    def test_async_force_csv_update_propagates_failure(self) -> None:
        coordinator = _make_coordinator()
        coordinator.csv_manager.async_update_csv_data = AsyncMock(return_value=False)

        assert asyncio.run(coordinator.async_force_csv_update()) is False


def test_restore_rejects_missing_station_object():
    coordinator = _make_coordinator()
    coordinator._store.async_load = AsyncMock(return_value={"station_info": []})
    asyncio.run(coordinator.async_restore())
    assert coordinator.data is None


def test_retry_after_without_explicit_time_zone(monkeypatch):
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: datetime(2025, 3, 1, 12, 0))
    error = _make_response_error(429, {"Retry-After": "Sat, 01 Mar 2025 12:00:20 -0000"})
    assert CarburantiDataUpdateCoordinator._get_retry_delay(error, 30) == 20


def test_naive_date_uses_utc_when_timezone_is_unavailable(monkeypatch):
    monkeypatch.setattr(coordinator_module.dt_util, "get_default_time_zone", lambda: None)
    assert (
        _make_coordinator()._parse_iso_datetime("2026-10-05T12:00:00")
        == "2026-10-05T12:00:00+00:00"
    )


def test_retry_after_is_capped_at_max_retry_after_seconds(monkeypatch):
    monkeypatch.setattr(
        coordinator_module.dt_util, "now", lambda: datetime(2025, 3, 1, 12, 0, tzinfo=UTC)
    )
    numeric_error = _make_response_error(429, {"Retry-After": "9999"})
    date_error = _make_response_error(429, {"Retry-After": "Sun, 02 Mar 2025 12:00:00 GMT"})
    assert CarburantiDataUpdateCoordinator._get_retry_delay(numeric_error, 30) == 300
    assert CarburantiDataUpdateCoordinator._get_retry_delay(date_error, 30) == 300


@pytest.mark.parametrize(
    "station_changes",
    [
        {"name": "Renamed station"},
        {"fuels": [{"name": "Benzina", "price": 1.9, "isSelf": True}]},
        {"orariapertura": [{"giornoSettimanaId": 1, "flagH24": True}]},
        {"services": [1]},
    ],
    ids=["station-info", "prices", "opening-hours", "services"],
)
def test_update_data_saves_only_meaningful_payload_changes(monkeypatch, station_changes) -> None:
    csv_manager = MagicMock()
    csv_manager.is_data_available.return_value = True
    csv_manager.get_station_by_id.return_value = {
        "latitude": 41.9,
        "longitude": 12.5,
        "operator": "Op",
        "municipality": "Roma",
        "province": "RM",
        "station_type": "Stradale",
    }
    entry = MagicMock(entry_id="entry_1", unique_id="12345", data={"station_id": "12345"})
    coordinator = CarburantiDataUpdateCoordinator(
        MagicMock(), entry, MagicMock(data=entry.data), csv_manager
    )
    coordinator._store = MagicMock(async_save=AsyncMock())

    raw_payload = {
        "id": 12345,
        "name": "Station",
        "fuels": [{"name": "Benzina", "price": 1.8, "isSelf": True}],
        "orariapertura": [],
        "services": [],
    }
    fetch = AsyncMock(side_effect=[raw_payload, raw_payload, {**raw_payload, **station_changes}])
    monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch)
    times = iter(
        [
            datetime(2026, 6, 1, 8, 0, tzinfo=UTC),
            datetime(2026, 6, 1, 9, 0, tzinfo=UTC),
            datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        ]
    )
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: next(times))

    first = asyncio.run(coordinator._async_update_data())
    coordinator.data = first
    coordinator._store.async_save.assert_awaited_once_with(first)
    # Confirm _process_station_data performed only a single CSV lookup.
    assert csv_manager.get_station_by_id.call_count == 1

    second = asyncio.run(coordinator._async_update_data())
    assert second["last_update"] != first["last_update"]
    coordinator._store.async_save.assert_awaited_once()

    coordinator.data = second
    third = asyncio.run(coordinator._async_update_data())
    assert coordinator._store.async_save.await_args_list == [call(first), call(third)]


def test_manual_refresh_fast_fails_without_retry_backoff(monkeypatch) -> None:
    csv_manager = MagicMock()
    csv_manager.is_data_available.return_value = True
    entry = MagicMock(entry_id="entry_1", unique_id="12345", data={"station_id": "12345"})
    coordinator = CarburantiDataUpdateCoordinator(
        MagicMock(), entry, MagicMock(data=entry.data), csv_manager
    )
    fetch_mock = AsyncMock(side_effect=TimeoutError("timeout"))
    retry_wait = AsyncMock(return_value=False)
    monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch_mock)
    monkeypatch.setattr(coordinator, "_async_wait_retry_delay", retry_wait)

    async def fake_request_refresh() -> None:
        with pytest.raises(coordinator_module.UpdateFailed, match="after 1 attempts"):
            await coordinator._async_fetch_station_data()

    coordinator.async_request_refresh = fake_request_refresh
    asyncio.run(coordinator.async_request_manual_refresh())

    fetch_mock.assert_awaited_once_with(
        coordinator.hass, coordinator.station_id, max_wait=api.INTERACTIVE_MAX_WAIT_SECONDS
    )
    retry_wait.assert_not_awaited()
    assert coordinator._fast_fail_next_refresh is False


def test_manual_and_scheduled_refresh_during_shared_backoff(monkeypatch) -> None:
    coordinator = _make_coordinator()
    coordinator._process_station_data = MagicMock(return_value={"ok": True})
    session = MagicMock()
    response = session.get.return_value.__aenter__.return_value
    response.status = 200
    response.json = AsyncMock(return_value={"id": "123", "name": "Station"})
    monkeypatch.setattr(api, "async_get_clientsession", lambda _: session)
    now = 100.0

    async def advance_clock(delay):
        nonlocal now
        now += delay

    sleep = AsyncMock(side_effect=advance_clock)
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(api.asyncio, "sleep", sleep)
    coordinator.async_request_refresh = coordinator._async_fetch_station_data

    async def refresh():
        await api._apply_rate_limit_backoff(coordinator.hass, 300)
        with pytest.raises(coordinator_module.UpdateFailed, match="429"):
            await coordinator.async_request_manual_refresh()
        sleep.assert_not_awaited()
        session.get.assert_not_called()

        assert await coordinator._async_fetch_station_data() == {"ok": True}
        sleep.assert_awaited_once_with(300)
        session.get.assert_called_once()

    asyncio.run(refresh())


def test_invalid_price_history_entries(monkeypatch):
    coordinator = _make_coordinator()
    coordinator.csv_manager.get_station_by_id.return_value = None
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: datetime(2025, 3, 4, tzinfo=UTC))
    coordinator.data = coordinator._process_station_data(
        {"id": 123, "fuels": [{"name": "Benzina", "isSelf": True, "price": 1.8}]}
    )
    coordinator.data["fuels"]["Benzina_self"]["price_history"] = [
        None,
        {"date": 4, "price": 1},
        {"date": "2025-03-01", "price": None},
        {"date": "2025-03-02", "price": 1.7},
    ]
    result = coordinator._process_station_data(
        {"id": 123, "fuels": [{"name": "Benzina", "isSelf": True, "price": None}]}
    )
    assert result["fuels"]["Benzina_self"]["price_history"] == [
        {"date": "2025-03-02", "price": 1.7}
    ]


@pytest.mark.parametrize("invalid_price", [0.0, -1.0, True, float("nan"), float("inf")])
def test_invalid_price_transition_skips_events_and_history(monkeypatch, invalid_price):
    coordinator = _make_coordinator()
    coordinator.csv_manager.get_station_by_id.return_value = None
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: datetime(2025, 3, 4, tzinfo=UTC))

    def update(price):
        coordinator.data = coordinator._process_station_data(
            {"id": 123, "fuels": [{"name": "Benzina", "isSelf": True, "price": price}]}
        )
        return coordinator.data["fuels"]["Benzina_self"]["price_history"]

    update(1.8).extend(
        [{"date": "2025-03-01", "price": 0.0}, {"date": "2025-03-02", "price": -1.0}]
    )
    coordinator.hass.bus.async_fire.reset_mock()

    assert update(invalid_price) == [{"date": "2025-03-04", "price": 1.8}]
    assert update(1.7) == [{"date": "2025-03-04", "price": 1.7}]
    coordinator.hass.bus.async_fire.assert_not_called()


def test_price_history_calendar_window(monkeypatch):
    coordinator = _make_coordinator()
    coordinator.csv_manager.get_station_by_id.return_value = None
    monkeypatch.setattr(
        coordinator_module.dt_util, "now", lambda: datetime(2025, 3, 31, tzinfo=UTC)
    )
    payload = {"id": 123, "fuels": [{"name": "Benzina", "isSelf": True, "price": 1.8}]}
    coordinator.data = coordinator._process_station_data(payload)
    coordinator.data["fuels"]["Benzina_self"]["price_history"] = [
        {"date": "2025-03-01", "price": 1.5},
        {"date": "2025-03-02", "price": 1.6},
        {"date": "2025-03-15", "price": 1.7},
        {"date": "2025-02-30", "price": 1.1},
        {"date": "20250303", "price": 1.2},
        {"date": "invalid", "price": 1.3},
    ]
    result = coordinator._process_station_data(payload)
    assert result["fuels"]["Benzina_self"]["price_history"] == [
        {"date": "2025-03-02", "price": 1.6},
        {"date": "2025-03-15", "price": 1.7},
        {"date": "2025-03-31", "price": 1.8},
    ]


@pytest.mark.parametrize("retry_delay", [60, 120])
@pytest.mark.parametrize("succeeds", [True, False])
def test_manual_refresh_interrupts_scheduled_retry(monkeypatch, retry_delay, succeeds):
    coordinator = _make_coordinator()
    cached = {"last": "known"}
    live = {"last": "live"}
    coordinator.data = cached
    coordinator._process_station_data = MagicMock(return_value=live)
    coordinator.async_request_refresh = AsyncMock()
    error = aiohttp.ClientConnectionError("temporary")
    fetch = AsyncMock(side_effect=[error, {} if succeeds else error])
    monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch)
    monkeypatch.setattr(coordinator_module, "RETRY_DELAYS", (retry_delay, 120))

    async def refresh():
        waiting = asyncio.Event()
        wait_retry_delay = coordinator._async_wait_retry_delay

        async def wait(delay):
            assert delay == retry_delay
            waiting.set()
            return await wait_retry_delay(delay)

        monkeypatch.setattr(coordinator, "_async_wait_retry_delay", wait)
        async with asyncio.TaskGroup() as tasks:
            scheduled = tasks.create_task(coordinator._async_update_data())
            await asyncio.wait_for(waiting.wait(), 1)
            await asyncio.wait_for(coordinator.async_request_manual_refresh(), 0.1)

        assert scheduled.result() is (live if succeeds else cached)
        assert coordinator.last_refresh_from_cache is not succeeds
        assert not coordinator._manual_refresh_wakeup.is_set()

    asyncio.run(refresh())
    assert fetch.await_args_list == [
        call(coordinator.hass, "123"),
        call(coordinator.hass, "123", max_wait=api.INTERACTIVE_MAX_WAIT_SECONDS),
    ]
    coordinator.async_request_refresh.assert_not_awaited()


def test_retry_delay_times_out_and_propagates_cancellation():
    coordinator = _make_coordinator()

    async def wait():
        assert not await coordinator._async_wait_retry_delay(0)
        waiting = asyncio.create_task(coordinator._async_wait_retry_delay(120))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting

    asyncio.run(wait())


def test_shutdown_interrupts_scheduled_retry(monkeypatch):
    coordinator = _make_coordinator()
    cached = {"last": "known"}
    coordinator.data = cached
    error = aiohttp.ClientConnectionError("temporary")
    fetch = AsyncMock(side_effect=error)
    monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch)
    monkeypatch.setattr(coordinator_module, "RETRY_DELAYS", (120,))

    async def run():
        waiting = asyncio.Event()
        wait_retry_delay = coordinator._async_wait_retry_delay

        async def wait(delay):
            waiting.set()
            return await wait_retry_delay(delay)

        monkeypatch.setattr(coordinator, "_async_wait_retry_delay", wait)
        async with asyncio.TaskGroup() as tasks:
            scheduled = tasks.create_task(coordinator._async_update_data())
            await asyncio.wait_for(waiting.wait(), 1)
            await asyncio.wait_for(coordinator.async_shutdown(), 0.1)

        assert scheduled.result() is cached
        assert coordinator._shutting_down is True

    asyncio.run(run())
    fetch.assert_awaited_once_with(coordinator.hass, "123")
