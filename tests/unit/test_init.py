"""Tests for integration setup helpers."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.osservaprezzi_carburanti import price_metadata as price_module
from custom_components.osservaprezzi_carburanti.csv_manager import (
    RegistrySnapshot,
    RegistryUnavailableError,
)

init_module = importlib.import_module("custom_components.osservaprezzi_carburanti")
services_module = importlib.import_module("custom_components.osservaprezzi_carburanti.services")
csv_module = importlib.import_module("custom_components.osservaprezzi_carburanti.csv_manager")


class FakeCSVManager:
    """Small async fake for service handler tests."""

    def __init__(
        self,
        load_result: bool = True,
        initialize_result: bool = True,
        clear_result: bool = True,
    ) -> None:
        """Initialize counters."""
        self.async_close = MagicMock()
        self.async_load_metadata = AsyncMock(return_value=False)
        self.clear_calls = 0
        self.initialize_calls = 0
        self.load_calls = 0
        self.load_result = load_result
        self.initialize_result = initialize_result
        self.clear_result = clear_result

    def registry_status(self):
        return {"last_update": None}

    async def async_clear_cache(self) -> bool:
        """Track cache clear calls."""
        self.clear_calls += 1
        return self.clear_result

    async def async_initialize(self) -> bool:
        """Track initialize calls."""
        self.initialize_calls += 1
        return self.initialize_result

    async def async_load_cached_data(self) -> bool:
        """Track cache load calls."""
        self.load_calls += 1
        return self.load_result


class FakeCoordinator:
    """Small coordinator fake for service handler tests."""

    def __init__(
        self,
        *args,
        update_result: bool = True,
        load_result: bool = True,
        initialize_result: bool = True,
        clear_result: bool = True,
        force_error: BaseException | None = None,
        refresh_error: BaseException | None = None,
    ) -> None:
        """Initialize counters."""
        self.csv_manager = (
            args[3]
            if len(args) > 3
            else FakeCSVManager(load_result, initialize_result, clear_result)
        )
        self.force_update_calls = 0
        self.refresh_calls = 0
        self.first_refresh_calls = 0
        self.shutdown_calls = 0
        self.update_result = update_result
        self.force_error = force_error
        self.refresh_error = refresh_error
        self.data = {}
        self.last_update_success = False
        self.last_refresh_from_cache = False
        self.station_not_found = False
        self._listeners = []
        self.config_entry = (
            args[1]
            if len(args) > 1
            else SimpleNamespace(data={init_module.CONF_STATION_ID: ""}, options={})
        )
        self.subentry = args[2] if len(args) > 2 else self.config_entry
        self.station_id = self.subentry.data[init_module.CONF_STATION_ID]
        self.raise_first_refresh = False

    async def async_restore(self) -> None:
        """Track persisted payload restoration."""

    async def async_config_entry_first_refresh(self) -> None:
        """Track first refresh calls."""
        self.first_refresh_calls += 1
        if self.raise_first_refresh:
            raise init_module.ConfigEntryNotReady("not ready")

    async def async_refresh(self) -> None:
        """Track background refreshes."""
        if self.refresh_error is not None:
            self.last_update_success = False
            raise self.refresh_error
        self.last_update_success = True
        for listener in self._listeners:
            listener()

    def async_add_listener(self, listener):
        """Track coordinator listeners."""
        self._listeners.append(listener)

        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    async def async_shutdown(self) -> None:
        """Track shutdown calls."""
        self.shutdown_calls += 1

    async def async_force_csv_update(self) -> bool:
        """Track forced CSV updates."""
        self.force_update_calls += 1
        if self.force_error is not None:
            raise self.force_error
        return self.update_result

    async def async_request_refresh(self) -> None:
        """Track coordinator refresh calls."""
        self.refresh_calls += 1
        if self.refresh_error is not None:
            raise self.refresh_error
        self.last_update_success = True
        for listener in self._listeners:
            listener()

    async def async_request_manual_refresh(self) -> None:
        """Delegate interactive manual refresh to the tracked refresh method."""
        await self.async_request_refresh()


class FakeEntityRegistry:
    """Small entity registry fake for migration tests."""

    def __init__(self, entities: dict[str, SimpleNamespace]) -> None:
        """Store entities and track updates/removals."""
        self.entities = entities
        self.updated: list[tuple[str, dict[str, object]]] = []
        self.removed: list[str] = []

    def async_update_entity(self, entity_id: str, **kwargs) -> None:
        """Track registry updates."""
        self.updated.append((entity_id, kwargs))

    def async_remove(self, entity_id: str) -> None:
        """Track registry removals."""
        self.removed.append(entity_id)


def _build_hass_with_services() -> tuple[MagicMock, dict[str, object]]:
    hass = MagicMock()
    registered_services: dict[str, object] = {}
    hass.async_create_task.side_effect = lambda coroutine, name=None: asyncio.create_task(
        coroutine, name=name
    )

    hass.config.path.return_value = ".storage"
    hass.async_add_executor_job = AsyncMock(
        side_effect=lambda job, *args: job(*args) if job is csv_module._load_json_file_sync else []
    )
    hass.configured_entries = []

    def entries(domain):
        stations = {
            key: SimpleNamespace(coordinator=value["coordinator"])
            for key, value in hass.data.get(domain, {}).items()
            if isinstance(value, dict) and value.get("coordinator") is not None
        }
        return hass.configured_entries + (
            [
                SimpleNamespace(
                    entry_id="service_fixture",
                    subentries={},
                    state=services_module.ConfigEntryState.LOADED,
                    runtime_data=SimpleNamespace(stations=stations),
                )
            ]
            if stations
            else []
        )

    hass.config_entries.async_entries.side_effect = entries

    def _register(domain, service, handler, **kwargs):
        registered_services[service] = handler

    hass.services.async_register.side_effect = _register
    return hass, registered_services


def _as_hub(entry):
    entry.async_create_background_task = lambda hass, coroutine, name: asyncio.create_task(
        coroutine, name=name
    )
    if not hasattr(entry, "data"):
        entry.data = {}
    station_id = str(entry.data.get("station_id", entry.entry_id))
    options = getattr(entry, "options", {})
    station_data = {**options, "station_id": station_id}
    entry.subentries = {
        station_id: SimpleNamespace(
            subentry_id=station_id, subentry_type="station", title=entry.title, data=station_data
        )
    }
    return entry


def test_force_csv_update_service_updates_shared_csv_once(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator()
    second = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    asyncio.run(registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace()))

    assert first.force_update_calls == 1
    assert second.force_update_calls == 0
    assert second.csv_manager.load_calls == 0
    assert first.refresh_calls == 1
    assert second.refresh_calls == 1


def test_force_csv_update_service_does_not_refresh_when_shared_update_fails(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator(update_result=False)
    second = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    with pytest.raises(services_module.HomeAssistantError, match="Unable to update"):
        asyncio.run(
            registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace())
        )

    assert first.force_update_calls == 1
    assert second.force_update_calls == 0
    assert second.csv_manager.load_calls == 0
    assert first.refresh_calls == 0
    assert second.refresh_calls == 0


def test_force_csv_update_service_does_not_reload_shared_manager(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator()
    second = FakeCoordinator(load_result=False)
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    asyncio.run(registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace()))

    assert second.csv_manager.load_calls == 0
    assert second.csv_manager.initialize_calls == 0
    assert first.refresh_calls == 1
    assert second.refresh_calls == 1


def test_force_csv_update_service_refreshes_all_with_shared_manager(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator()
    second = FakeCoordinator(load_result=False, initialize_result=False)
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    asyncio.run(registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace()))

    assert second.csv_manager.load_calls == 0
    assert second.csv_manager.initialize_calls == 0
    assert first.refresh_calls == 1
    assert second.refresh_calls == 1


def test_clear_cache_service_clears_shared_csv_once(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator()
    second = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    asyncio.run(registered_services[services_module.SERVICE_CLEAR_CACHE](SimpleNamespace()))

    assert first.csv_manager.clear_calls == 1
    assert second.csv_manager.clear_calls == 0
    assert first.csv_manager.initialize_calls == 1
    assert second.csv_manager.load_calls == 0
    assert second.csv_manager.initialize_calls == 0
    assert first.refresh_calls == 1
    assert second.refresh_calls == 1


def test_clear_cache_service_does_not_refresh_when_clear_fails(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator(clear_result=False)
    second = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    with pytest.raises(services_module.HomeAssistantError, match="Unable to reset"):
        asyncio.run(registered_services[services_module.SERVICE_CLEAR_CACHE](SimpleNamespace()))

    assert first.csv_manager.clear_calls == 1
    assert first.csv_manager.initialize_calls == 0
    assert second.csv_manager.load_calls == 0
    assert first.refresh_calls == 0
    assert second.refresh_calls == 0


def test_clear_cache_service_does_not_refresh_when_primary_initialize_fails(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator(initialize_result=False)
    second = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    with pytest.raises(services_module.HomeAssistantError, match="Unable to reset"):
        asyncio.run(registered_services[services_module.SERVICE_CLEAR_CACHE](SimpleNamespace()))

    assert first.csv_manager.clear_calls == 1
    assert first.csv_manager.initialize_calls == 1
    assert second.csv_manager.load_calls == 0
    assert first.refresh_calls == 0
    assert second.refresh_calls == 0


def test_clear_cache_service_does_not_reload_shared_manager(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator()
    second = FakeCoordinator(load_result=False)
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    asyncio.run(registered_services[services_module.SERVICE_CLEAR_CACHE](SimpleNamespace()))

    assert first.csv_manager.clear_calls == 1
    assert second.csv_manager.clear_calls == 0
    assert second.csv_manager.load_calls == 0
    assert second.csv_manager.initialize_calls == 0
    assert first.refresh_calls == 1
    assert second.refresh_calls == 1


def test_clear_cache_service_refreshes_all_with_shared_manager(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator()
    second = FakeCoordinator(load_result=False, initialize_result=False)
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    asyncio.run(registered_services[services_module.SERVICE_CLEAR_CACHE](SimpleNamespace()))

    assert second.csv_manager.load_calls == 0
    assert second.csv_manager.initialize_calls == 0
    assert first.refresh_calls == 1
    assert second.refresh_calls == 1


def test_async_setup_registers_global_services_without_entries() -> None:
    hass, registered_services = _build_hass_with_services()
    hass.data = {}

    result = asyncio.run(init_module.async_setup(hass, {}))

    assert result is True
    assert services_module.SERVICE_FORCE_CSV_UPDATE in registered_services
    assert services_module.SERVICE_CLEAR_CACHE in registered_services
    assert services_module.SERVICE_COMPARE_STATIONS in registered_services
    assert services_module.SERVICE_REFRESH_PRICES in registered_services
    assert services_module.SERVICE_SEARCH_REGISTRY in registered_services


def test_register_services_is_idempotent() -> None:
    hass, registered_services = _build_hass_with_services()
    hass.data = {init_module.DOMAIN: {services_module._SERVICES_REGISTERED: True}}

    init_module._async_register_services(hass)

    assert registered_services == {}


def test_cache_services_raise_when_no_coordinators(monkeypatch) -> None:
    hass, registered_services = _build_hass_with_services()
    hass.data = {init_module.DOMAIN: {"other": object()}}

    init_module._async_register_services(hass)

    manager = MagicMock()
    manager.async_update_csv_data = AsyncMock(return_value=True)
    manager.async_clear_cache = AsyncMock(return_value=True)
    manager.async_initialize = AsyncMock(return_value=True)
    monkeypatch.setattr(services_module, "get_shared_csv_manager", lambda hass: manager)
    asyncio.run(registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace()))
    asyncio.run(registered_services[services_module.SERVICE_CLEAR_CACHE](SimpleNamespace()))
    manager.async_update_csv_data.assert_awaited_once_with(force_update=True)
    manager.async_clear_cache.assert_awaited_once()
    result = asyncio.run(
        registered_services[services_module.SERVICE_COMPARE_STATIONS](SimpleNamespace(data={}))
    )

    assert result == {"stations": {}, "ranking": []}
    with pytest.raises(services_module.ServiceValidationError, match="No matching"):
        asyncio.run(
            registered_services[services_module.SERVICE_REFRESH_PRICES](SimpleNamespace(data={}))
        )


def test_force_csv_update_translates_manager_exception(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    coordinator = FakeCoordinator(force_error=RuntimeError("private path: /tmp/cache.csv"))
    hass.data = {init_module.DOMAIN: {"entry_1": {"coordinator": coordinator}}}
    init_module._async_register_services(hass)

    with pytest.raises(services_module.HomeAssistantError, match="Unable to update") as exc_info:
        asyncio.run(
            registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace())
        )

    assert "/tmp" not in str(exc_info.value)


def test_clear_cache_translates_manager_exception(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    coordinator = FakeCoordinator()
    coordinator.csv_manager.async_clear_cache = AsyncMock(side_effect=RuntimeError("private data"))
    hass.data = {init_module.DOMAIN: {"entry_1": {"coordinator": coordinator}}}
    init_module._async_register_services(hass)

    with pytest.raises(services_module.HomeAssistantError, match="Unable to reset") as exc_info:
        asyncio.run(registered_services[services_module.SERVICE_CLEAR_CACHE](SimpleNamespace()))

    assert "private data" not in str(exc_info.value)


def test_force_csv_update_attempts_all_refreshes_before_raising(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator(refresh_error=RuntimeError("first failed"))
    second = FakeCoordinator(refresh_error=RuntimeError("second failed"))
    third = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
            "entry_3": {"coordinator": third},
        }
    }
    init_module._async_register_services(hass)

    with pytest.raises(services_module.HomeAssistantError, match=r"2 station refresh\(es\) failed"):
        asyncio.run(
            registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace())
        )

    assert [first.refresh_calls, second.refresh_calls, third.refresh_calls] == [1, 1, 1]


def test_force_csv_update_propagates_cancellation(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    coordinator = FakeCoordinator(force_error=asyncio.CancelledError())
    hass.data = {init_module.DOMAIN: {"entry_1": {"coordinator": coordinator}}}
    init_module._async_register_services(hass)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            registered_services[services_module.SERVICE_FORCE_CSV_UPDATE](SimpleNamespace())
        )


def test_compare_stations_service_returns_station_payload(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    monkeypatch.setattr(
        price_module.dt_util,
        "now",
        lambda: datetime(2026, 6, 1, 8, tzinfo=UTC),
    )
    monkeypatch.setattr(price_module.dt_util, "parse_datetime", datetime.fromisoformat)
    first = FakeCoordinator()
    first.data = {
        "station_info": {
            "id": "123",
            "nomeImpianto": "Station Display",
            "brand": "Brand",
            "address": "Street",
        },
        "fuels": {
            "benzina_self": {
                "price": 1.8,
                "previous_price": 1.7,
                "price_changed_at": "2026-06-01T08:00:00+02:00",
                "is_self": True,
                "last_update": "2026-06-01T08:00:00+02:00",
            }
        },
    }
    second = FakeCoordinator()
    second.data = {}
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        },
    }

    init_module._async_register_services(hass)
    result = asyncio.run(
        registered_services[services_module.SERVICE_COMPARE_STATIONS](SimpleNamespace(data={}))
    )

    assert result["stations"] == {
        "entry_1": {
            "station_name": "Station Display",
            "station_id": "123",
            "brand": "Brand",
            "address": "Street",
            "fuels": {
                "benzina_self": {
                    "price": 1.8,
                    "unit": "€/L",
                    "previous_price": 1.7,
                    "price_changed_at": "2026-06-01T08:00:00+02:00",
                    "service_mode": "self",
                    "last_update": "2026-06-01T08:00:00+02:00",
                    "price_delta": 0.1,
                    "price_direction": "up",
                    "price_is_stale": False,
                }
            },
        }
    }
    assert result["ranking"] == [
        {
            "subentry_id": "entry_1",
            "station_id": "123",
            "station_name": "Station Display",
            "brand": "Brand",
            "address": "Street",
            "fuel_key": "benzina_self",
            "fuel_name": "Benzina",
            "service_mode": "self",
            "price": 1.8,
            "unit": "€/L",
            "price_is_stale": False,
        }
    ]


def test_refresh_prices_service_supports_all_and_station_subset(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    first = FakeCoordinator()
    first.station_id = "123"
    first.subentry = SimpleNamespace(data={init_module.CONF_STATION_ID: "123"})
    second = FakeCoordinator()
    second.station_id = "456"
    second.subentry = SimpleNamespace(data={init_module.CONF_STATION_ID: "456"})
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": first},
            "entry_2": {"coordinator": second},
        }
    }
    init_module._async_register_services(hass)

    result = asyncio.run(
        registered_services[services_module.SERVICE_REFRESH_PRICES](SimpleNamespace(data={}))
    )
    assert result == {
        "refreshed_station_ids": ["123", "456"],
        "refreshed_count": 2,
    }

    result = asyncio.run(
        registered_services[services_module.SERVICE_REFRESH_PRICES](
            SimpleNamespace(data={"station_ids": [" 456 ", "", "missing"]})
        )
    )
    assert result == {
        "refreshed_station_ids": ["456"],
        "refreshed_count": 1,
    }
    assert first.refresh_calls == 1
    assert second.refresh_calls == 2


def test_refresh_prices_service_rejects_unknown_station(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    coordinator = FakeCoordinator()
    coordinator.station_id = "123"
    coordinator.subentry = SimpleNamespace(data={init_module.CONF_STATION_ID: "123"})
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": coordinator},
        }
    }
    init_module._async_register_services(hass)

    with pytest.raises(services_module.ServiceValidationError, match="No matching"):
        asyncio.run(
            registered_services[services_module.SERVICE_REFRESH_PRICES](
                SimpleNamespace(data={"station_ids": ["999"]})
            )
        )


def test_search_registry_service_returns_public_matches(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered_services = _build_hass_with_services()
    hass.async_add_executor_job = AsyncMock(side_effect=lambda function, *args: function(*args))
    coordinator = FakeCoordinator()
    coordinator.station_id = "123"
    coordinator.subentry = SimpleNamespace(data={init_module.CONF_STATION_ID: "123"})
    hass.data = {
        init_module.DOMAIN: {
            "entry_1": {"coordinator": coordinator},
        }
    }
    manager = MagicMock()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(
                {
                    "id": "123",
                    "name": "Station",
                    "brand": "Brand",
                    "address": "Via Roma 1",
                    "municipality": "Roma",
                    "province": "RM",
                    "station_type": "Stradale",
                },
            ),
            updated_at=datetime(2026, 7, 28, tzinfo=UTC),
            is_stale=True,
        )
    )
    monkeypatch.setattr(services_module, "get_shared_csv_manager", lambda hass: manager)
    init_module._async_register_services(hass)

    result = asyncio.run(
        registered_services[services_module.SERVICE_SEARCH_REGISTRY](
            SimpleNamespace(
                data={
                    "query": "Brand",
                    "municipality": "Roma",
                    "province": "RM",
                    "station_type": "strada",
                    "limit": 5,
                }
            )
        )
    )

    assert result == {
        "results": [
            {
                "station_id": "123",
                "name": "Station",
                "brand": "Brand",
                "address": "Via Roma 1",
                "municipality": "Roma",
                "province": "RM",
                "station_type": "Stradale",
                "configured": True,
            }
        ],
        "result_count": 1,
        "registry_updated": "2026-07-28T00:00:00+00:00",
        "registry_is_stale": True,
    }
    manager.async_ensure_registry.assert_awaited_once_with(allow_stale=True)


def test_search_registry_service_handles_missing_timestamp_and_error(
    monkeypatch,
) -> None:
    hass, registered_services = _build_hass_with_services()
    hass.data = {}
    hass.async_add_executor_job = AsyncMock(side_effect=lambda function, *args: function(*args))
    manager = MagicMock()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(),
            updated_at=None,
            is_stale=False,
        )
    )
    monkeypatch.setattr(services_module, "get_shared_csv_manager", lambda hass: manager)
    init_module._async_register_services(hass)

    result = asyncio.run(
        registered_services[services_module.SERVICE_SEARCH_REGISTRY](SimpleNamespace(data={}))
    )
    assert result["registry_updated"] is None
    assert result["results"] == []

    manager.async_ensure_registry = AsyncMock(side_effect=RegistryUnavailableError("offline"))
    with pytest.raises(services_module.HomeAssistantError, match="registry is unavailable"):
        asyncio.run(
            registered_services[services_module.SERVICE_SEARCH_REGISTRY](SimpleNamespace(data={}))
        )


def test_setup_entry_keeps_registered_services(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", lambda *args: lambda: None)
    monkeypatch.setattr(init_module, "async_track_time_interval", lambda *args: lambda: None)
    monkeypatch.setattr(
        init_module.er,
        "async_get",
        lambda hass: FakeEntityRegistry({}),
    )

    hass, registered_services = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        unique_id="station_1",
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )

    assert asyncio.run(init_module.async_setup(hass, {}))
    original_services = registered_services.copy()
    hass.services.async_register.reset_mock()

    asyncio.run(init_module.async_setup_entry(hass, _as_hub(entry)))

    hass.services.async_register.assert_not_called()
    assert registered_services == original_services


def test_two_entries_share_one_manager_and_registry_timer(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(csv_module, "CSVStationManager", FakeCSVManager)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", lambda *args: lambda: None)
    registry_listener = MagicMock()
    track_registry = MagicMock(return_value=registry_listener)
    monkeypatch.setattr(init_module, "async_track_time_interval", track_registry)
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))

    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    def make_entry(entry_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            entry_id=entry_id,
            title=entry_id,
            unique_id=entry_id,
            data={"station_id": entry_id},
            options={},
            async_on_unload=MagicMock(),
            add_update_listener=MagicMock(return_value=lambda: None),
        )

    first = make_entry("entry_1")
    second = make_entry("entry_2")
    hass.configured_entries = [_as_hub(first), _as_hub(second)]
    assert asyncio.run(init_module.async_setup_entry(hass, first)) is True
    assert asyncio.run(init_module.async_setup_entry(hass, second)) is True

    domain_data = hass.data[init_module.DOMAIN]
    shared_manager = domain_data[init_module._CSV_MANAGER]
    assert (
        next(iter(first.runtime_data.stations.values())).coordinator.csv_manager is shared_manager
    )
    assert (
        next(iter(second.runtime_data.stations.values())).coordinator.csv_manager is shared_manager
    )
    track_registry.assert_called_once()
    shared_manager.async_periodic_update = AsyncMock(return_value=False)
    registry_callback = track_registry.call_args.args[1]
    asyncio.run(registry_callback(datetime(2026, 1, 1)))
    shared_manager.async_periodic_update.assert_awaited_once()
    init_module.issue_registry.async_create_issue.assert_called()
    monkeypatch.setattr(shared_manager, "registry_status", lambda: {"last_update": "recent"})
    monkeypatch.setattr(init_module.dt_util, "parse_datetime", lambda value: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module.dt_util, "now", lambda: datetime(2026, 1, 2))
    asyncio.run(registry_callback(datetime(2026, 1, 1)))
    shared_manager.async_periodic_update.return_value = True
    asyncio.run(registry_callback(datetime(2026, 1, 2)))
    assert shared_manager.async_periodic_update.await_count == 3
    init_module.issue_registry.async_delete_issue.assert_called_with(
        hass, init_module.DOMAIN, "csv_registry_stale"
    )

    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    assert asyncio.run(init_module.async_unload_entry(hass, second)) is True
    registry_listener.assert_not_called()
    shared_manager.async_close.assert_not_called()
    assert domain_data[init_module._CSV_MANAGER] is shared_manager

    assert asyncio.run(init_module.async_unload_entry(hass, first)) is True
    registry_listener.assert_called_once()
    shared_manager.async_close.assert_called_once()
    assert init_module._CSV_MANAGER not in domain_data
    assert init_module._CSV_UPDATE_LISTENER not in domain_data


@pytest.mark.parametrize(
    "setup_error",
    [RuntimeError("platform setup failed"), asyncio.CancelledError()],
)
@pytest.mark.parametrize("other_entry_loaded", [True, False])
@pytest.mark.parametrize("platform_unload_raises", [False, True])
def test_setup_entry_rolls_back_when_platform_forwarding_fails(
    monkeypatch,
    caplog,
    setup_error: BaseException,
    other_entry_loaded: bool,
    platform_unload_raises: bool,
) -> None:
    created_coordinators = []

    class TrackingCoordinator(FakeCoordinator):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created_coordinators.append(self)

    shared_manager = FakeCSVManager()
    registry_listeners = []
    cron_listeners = []

    def get_shared_manager(hass):
        hass.data.setdefault(init_module.DOMAIN, {})[init_module._CSV_MANAGER] = shared_manager
        return shared_manager

    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", TrackingCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", TrackingCoordinator)
    monkeypatch.setattr(init_module, "get_shared_csv_manager", get_shared_manager)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))

    def track_registry(hass, callback, interval):
        listener = MagicMock()
        registry_listeners.append(listener)
        return listener

    monkeypatch.setattr(init_module, "async_track_time_interval", track_registry)

    def track_cron(hass, callback, when):
        listener = MagicMock()
        cron_listeners.append(listener)
        return listener

    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", track_cron)
    monkeypatch.setattr(init_module.dt_util, "as_utc", lambda value: value)
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))

    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)
    if platform_unload_raises:
        hass.config_entries.async_unload_platforms.side_effect = RuntimeError(
            "platform unload failed"
        )
    created_platforms = []
    monkeypatch.setattr(
        init_module.entity_platform,
        "async_get_platforms",
        lambda hass, domain: created_platforms,
    )
    failed_entry_for_forward = None

    async def forward_entry(entry, platforms):
        if entry is failed_entry_for_forward:
            created_platforms.append(
                SimpleNamespace(domain=str(init_module.PLATFORMS[0]), config_entry=entry)
            )
            raise setup_error

    hass.config_entries.async_forward_entry_setups.side_effect = forward_entry

    def make_entry(entry_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            entry_id=entry_id,
            title=entry_id,
            unique_id=entry_id,
            data={"station_id": entry_id},
            options={},
            async_on_unload=MagicMock(),
            add_update_listener=MagicMock(return_value=lambda: None),
        )

    if other_entry_loaded:
        first_entry = make_entry("entry_1")
        hass.configured_entries.append(first_entry)
        assert asyncio.run(init_module.async_setup_entry(hass, _as_hub(first_entry))) is True
        first_coordinator = next(iter(first_entry.runtime_data.stations.values())).coordinator
        first_cron_listener = cron_listeners[0]
        failed_entry_id = "entry_2"
        failed_listener_index = 1
    else:
        first_coordinator = None
        first_cron_listener = None
        failed_entry_id = "entry_1"
        failed_listener_index = 0

    failed_entry = make_entry(failed_entry_id)
    failed_entry_for_forward = failed_entry

    if isinstance(setup_error, asyncio.CancelledError):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(init_module.async_setup_entry(hass, _as_hub(failed_entry)))
    else:
        with pytest.raises(RuntimeError, match="platform setup failed"):
            asyncio.run(init_module.async_setup_entry(hass, _as_hub(failed_entry)))

    domain_data = hass.data[init_module.DOMAIN]
    assert failed_entry_id not in domain_data
    failed_coordinator_index = 1 if other_entry_loaded else 0
    failed_coordinator = created_coordinators[failed_coordinator_index]
    assert failed_coordinator.shutdown_calls == 1
    assert failed_coordinator._listeners == []
    assert cron_listeners[failed_listener_index].call_count == 1
    hass.config_entries.async_unload_platforms.assert_awaited_once_with(
        failed_entry, [str(init_module.PLATFORMS[0])]
    )
    if platform_unload_raises:
        assert "Failed to roll back setup" in caplog.text
        assert "platform unload failed" in caplog.text
    else:
        assert "Failed to unload platforms after setup failure" in caplog.text
    if other_entry_loaded:
        assert (
            next(iter(first_entry.runtime_data.stations.values())).coordinator is first_coordinator
        )
        assert domain_data[init_module._CSV_MANAGER] is shared_manager
        assert domain_data[init_module._CSV_UPDATE_LISTENER] is registry_listeners[0]
        assert first_coordinator.shutdown_calls == 0
        first_cron_listener.assert_not_called()
        registry_listeners[0].assert_not_called()
    else:
        assert init_module._CSV_MANAGER not in domain_data
        assert init_module._CSV_UPDATE_LISTENER not in domain_data
        registry_listeners[0].assert_called_once()

    hass.config_entries.async_forward_entry_setups.side_effect = None
    retry_entry = _as_hub(make_entry(failed_entry_id))
    assert asyncio.run(init_module.async_setup_entry(hass, retry_entry)) is True
    assert (
        next(iter(retry_entry.runtime_data.stations.values())).coordinator
        is created_coordinators[-1]
    )
    assert len(cron_listeners) == failed_listener_index + 2
    cron_listeners[-1].assert_not_called()
    if other_entry_loaded:
        assert len(registry_listeners) == 1
        registry_listeners[0].assert_not_called()
    else:
        assert len(registry_listeners) == 2
        registry_listeners[0].assert_called_once()
        registry_listeners[1].assert_not_called()


def test_setup_entry_releases_csv_owner_when_restore_is_cancelled(monkeypatch) -> None:
    created_coordinators = []

    class CancelledRestoreCoordinator(FakeCoordinator):
        async def async_restore(self) -> None:
            raise asyncio.CancelledError

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created_coordinators.append(self)

    shared_manager = FakeCSVManager()
    registry_listener = MagicMock()

    def get_shared_manager(hass):
        hass.data.setdefault(init_module.DOMAIN, {})[init_module._CSV_MANAGER] = shared_manager
        return shared_manager

    monkeypatch.setattr(
        init_module,
        "CarburantiDataUpdateCoordinator",
        CancelledRestoreCoordinator,
    )
    monkeypatch.setattr(init_module, "get_shared_csv_manager", get_shared_manager)
    monkeypatch.setattr(
        init_module,
        "async_track_time_interval",
        lambda *args: registry_listener,
    )

    hass, _ = _build_hass_with_services()
    hass.data = {}
    entry = SimpleNamespace(entry_id="entry_1", title="entry_1", options={})

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(init_module.async_setup_entry(hass, _as_hub(entry)))

    assert created_coordinators[0].shutdown_calls == 1
    registry_listener.assert_called_once()
    assert hass.data[init_module.DOMAIN] == {}


def test_cancelled_restore_preserves_shared_resources_for_another_restoring_entry(
    monkeypatch,
) -> None:
    """Do not drop registry ownership while a concurrent entry restores storage."""

    async def run_setup() -> None:
        restore_started = asyncio.Event()
        release_restore = asyncio.Event()

        class BlockingCoordinator(FakeCoordinator):
            async def async_restore(self) -> None:
                if self.config_entry.entry_id == "pending":
                    restore_started.set()
                    await release_restore.wait()
                else:
                    raise asyncio.CancelledError

        monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", BlockingCoordinator)
        monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
        monkeypatch.setattr(init_module.dt_util, "as_utc", lambda value: value)
        monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))
        registry_listener = MagicMock()
        monkeypatch.setattr(
            init_module, "async_track_time_interval", lambda *args: registry_listener
        )
        monkeypatch.setattr(init_module, "async_track_point_in_utc_time", lambda *args: MagicMock())
        hass, _ = _build_hass_with_services()
        hass.data = {}
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

        def entry(entry_id: str) -> SimpleNamespace:
            return SimpleNamespace(
                entry_id=entry_id,
                title=entry_id,
                unique_id=entry_id,
                data={"station_id": entry_id},
                options={},
                async_on_unload=MagicMock(),
                add_update_listener=MagicMock(),
            )

        pending = entry("pending")
        hass.configured_entries = [pending]
        task = asyncio.create_task(init_module.async_setup_entry(hass, _as_hub(pending)))
        await restore_started.wait()
        manager = hass.data[init_module.DOMAIN][init_module._CSV_MANAGER]
        try:
            with pytest.raises(asyncio.CancelledError):
                await init_module.async_setup_entry(hass, _as_hub(entry("cancelled")))
            assert hass.data[init_module.DOMAIN][init_module._CSV_MANAGER] is manager
            registry_listener.assert_not_called()
        finally:
            release_restore.set()
            await task
            await init_module.async_unload_entry(hass, pending)
        registry_listener.assert_called_once()

    asyncio.run(run_setup())


def test_setup_entry_adds_registry_timer_to_manager_created_by_config_flow(
    monkeypatch,
) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(csv_module, "CSVStationManager", FakeCSVManager)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", lambda *args: lambda: None)
    registry_listener = MagicMock()
    track_registry = MagicMock(return_value=registry_listener)
    monkeypatch.setattr(init_module, "async_track_time_interval", track_registry)
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))

    hass, _ = _build_hass_with_services()
    shared_manager = FakeCSVManager()
    hass.data = {
        init_module.DOMAIN: {
            init_module._CSV_MANAGER: shared_manager,
        }
    }
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="entry_1",
        unique_id="entry_1",
        data={"station_id": "entry_1"},
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )

    assert asyncio.run(init_module.async_setup_entry(hass, _as_hub(entry))) is True

    assert hass.data[init_module.DOMAIN][init_module._CSV_MANAGER] is shared_manager
    track_registry.assert_called_once()
    assert hass.data[init_module.DOMAIN][init_module._CSV_UPDATE_LISTENER] is registry_listener


def test_cleanup_legacy_entity_registry_clears_old_default_name(monkeypatch) -> None:
    registry = FakeEntityRegistry(
        {
            "sensor.station_location": SimpleNamespace(
                domain="sensor",
                entity_id="sensor.station_location",
                platform=init_module.DOMAIN,
                config_entry_id="entry_1",
                unique_id="123_location",
                name="Location",
            )
        }
    )
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry)
    entry = SimpleNamespace(entry_id="entry_1", data={"station_id": "123"})

    entry.subentries = {"sub": SimpleNamespace(subentry_type="station", data=entry.data)}
    init_module._async_cleanup_legacy_entity_registry(MagicMock(), entry, entry.data["station_id"])

    assert registry.updated == [("sensor.station_location", {"name": None})]
    assert registry.removed == []


def test_cleanup_legacy_entity_registry_keeps_custom_name(monkeypatch) -> None:
    registry = FakeEntityRegistry(
        {
            "sensor.station_location": SimpleNamespace(
                domain="sensor",
                entity_id="sensor.station_location",
                platform=init_module.DOMAIN,
                config_entry_id="entry_1",
                unique_id="123_location",
                name="Marchio preferito",
            )
        }
    )
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry)
    entry = SimpleNamespace(entry_id="entry_1", data={"station_id": "123"})

    entry.subentries = {"sub": SimpleNamespace(subentry_type="station", data=entry.data)}
    init_module._async_cleanup_legacy_entity_registry(MagicMock(), entry, entry.data["station_id"])

    assert registry.updated == []
    assert registry.removed == []


def test_orphan_cleanup_preserves_unloaded_entries_and_legacy_storage(
    monkeypatch, tmp_path
) -> None:
    domain = init_module.DOMAIN
    for name in ("active", "legacy", "orphan"):
        (tmp_path / f"{domain}.{name}.data").touch()
    (tmp_path / "other.orphan.data").touch()
    hass = MagicMock()
    hass.config.path.return_value = str(tmp_path)

    async def run_executor(job):
        return job()

    hass.async_add_executor_job = run_executor
    hass.config_entries.async_entries.return_value = [
        SimpleNamespace(entry_id="hub", subentries={"active": object()}),
        SimpleNamespace(entry_id="legacy", subentries={}),
    ]
    store = MagicMock(async_remove=AsyncMock())
    store_class = MagicMock(return_value=store)
    monkeypatch.setattr(init_module, "Store", store_class)
    delete_issue = MagicMock()
    monkeypatch.setattr(init_module.issue_registry, "async_delete_issue", delete_issue)
    monkeypatch.setattr(
        init_module.issue_registry,
        "async_get",
        lambda hass: SimpleNamespace(
            issues={
                (domain, "station_not_found_active"): None,
                (domain, "station_not_found_orphan"): None,
                (domain, "csv_registry_stale"): None,
                ("other", "station_not_found_orphan"): None,
            }
        ),
    )

    asyncio.run(init_module._async_cleanup_orphaned_stations(hass))

    store_class.assert_called_once_with(hass, 1, f"{domain}.orphan.data")
    store.async_remove.assert_awaited_once()
    delete_issue.assert_called_once_with(hass, domain, "station_not_found_orphan")


def test_refresh_cannot_recreate_repair_for_removed_subentry(monkeypatch) -> None:
    create_issue = MagicMock()
    monkeypatch.setattr(init_module.issue_registry, "async_create_issue", create_issue)
    init_module._async_create_station_not_found_issue(
        MagicMock(), SimpleNamespace(subentries={}), SimpleNamespace(subentry_id="removed")
    )
    create_issue.assert_not_called()


def test_stale_cleanup_matches_each_entity_to_its_own_subentry(monkeypatch) -> None:
    entry = SimpleNamespace(
        entry_id="hub",
        options={},
        subentries={
            key: SimpleNamespace(subentry_type="station", data={"station_id": station_id})
            for key, station_id in (("first", "123"), ("second", "456"))
        },
    )
    registry = FakeEntityRegistry(
        {
            entity_id: SimpleNamespace(
                entity_id=entity_id,
                domain="sensor",
                unique_id=unique_id,
                config_entry_id=entry_id,
                config_subentry_id=subentry_id,
            )
            for entity_id, unique_id, entry_id, subentry_id in (
                ("sensor.hub", "new_hub_entity", "hub", None),
                ("sensor.station", "123_location", "hub", "first"),
                ("sensor.replaced", "456_location", "hub", "first"),
                ("sensor.removed", "789_location", "hub", "deleted"),
                ("sensor.other_entry", "789_location", "other", "deleted"),
            )
        }
    )
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry)

    init_module._async_cleanup_stale_registry(MagicMock(), entry, MagicMock(), "hub_device")

    assert registry.removed == ["sensor.replaced", "sensor.removed"]
    assert registry.updated == []


@pytest.mark.parametrize(
    ("market_options", "removed_market_fuels"),
    [
        ({}, ["blue_diesel", "hvo"]),
        ({"market_summary_fuels": ["---", "   "]}, ["blue_diesel", "hvo"]),
        ({"market_summary_fuels": ["BENZINA"]}, ["gpl", "blue_diesel", "hvo"]),
        ({"market_summary_fuels": [" Blue Diesel ", " HVO ", "---", "   "]}, ["benzina", "gpl"]),
        ({"market_summary_enabled": False}, ["benzina", "gpl", "blue_diesel", "hvo"]),
    ],
)
def test_stale_cleanup_removes_only_excluded_sensors(
    monkeypatch, market_options, removed_market_fuels
) -> None:
    entry = SimpleNamespace(
        entry_id="hub",
        options={
            "tracked_fuels": [" benzina ", " Diesel Premium ", "   "],
            "tracked_service_modes": ["SERVITO"],
            **market_options,
        },
        subentries={
            "inherited": SimpleNamespace(subentry_type="station", data={"station_id": "123"}),
            "overridden": SimpleNamespace(
                subentry_type="station",
                data={"station_id": "456", "tracked_fuels": [], "tracked_service_modes": []},
            ),
        },
    )
    entities = (
        [
            ("sensor", "123_" + suffix, "inherited")
            for suffix in (
                "Benzina_servito",
                "Benzina_self",
                "GPL_servito",
                "Diesel_Premium_servito",
                "location",
                "next_change",
                "company",
                "phoneNumber",
                "email",
                "website",
            )
        ]
        + [
            ("binary_sensor", "123_GPL_self", "inherited"),
            ("sensor", "456_GPL_self", "overridden"),
            ("button", "hub_refresh_all_prices", None),
            ("sensor", "hub_csv_registry_last_update", None),
            ("sensor", "hub_monitored_stations", None),
        ]
        + [
            ("sensor", f"market_{kind}_{fuel}", None)
            for fuel in ("benzina", "gpl", "blue_diesel", "hvo")
            for kind in ("cheapest", "average")
        ]
    )
    registry = FakeEntityRegistry(
        {
            f"{domain}.{unique_id}": SimpleNamespace(
                entity_id=f"{domain}.{unique_id}",
                domain=domain,
                unique_id=unique_id,
                config_entry_id=entry.entry_id,
                config_subentry_id=subentry_id,
            )
            for domain, unique_id, subentry_id in entities
        }
    )
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry)

    init_module._async_cleanup_stale_registry(MagicMock(), entry, MagicMock(), "hub_device")

    assert registry.removed == [
        "sensor.123_Benzina_self",
        "sensor.123_GPL_servito",
        *(
            f"sensor.market_{kind}_{fuel}"
            for fuel in removed_market_fuels
            for kind in ("cheapest", "average")
        ),
    ]


@pytest.mark.parametrize("suffix", ["address", "nomeImpianto", "name", "id", "brand"])
def test_cleanup_legacy_entity_registry_removes_stale_sensors(monkeypatch, suffix) -> None:
    registry = FakeEntityRegistry(
        {
            "sensor.station_address": SimpleNamespace(
                domain="sensor",
                entity_id="sensor.station_address",
                platform=init_module.DOMAIN,
                config_entry_id="entry_1",
                unique_id=f"123_{suffix}",
                name="Address",
            )
        }
    )
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry)
    entry = SimpleNamespace(entry_id="entry_1", data={"station_id": "123"})

    entry.subentries = {"sub": SimpleNamespace(subentry_type="station", data=entry.data)}
    init_module._async_cleanup_legacy_entity_registry(MagicMock(), entry, entry.data["station_id"])

    assert registry.updated == []
    assert registry.removed == ["sensor.station_address"]


@pytest.mark.parametrize(
    ("domain", "suffix", "removed"),
    [
        ("sensor", "service_1", True),
        ("sensor", "open_closed", True),
        ("binary_sensor", "open_closed", False),
        *(("binary_sensor", f"service_{number}", False) for number in range(1, 12)),
        ("button", "refresh_prices", False),
        *(
            ("sensor", suffix, False)
            for suffix in (
                "Benzina_self",
                "Benzina_servito",
                "location",
                "next_change",
                "company",
                "phoneNumber",
                "email",
                "website",
            )
        ),
        ("geo_location", "geo", True),
    ],
)
def test_cleanup_legacy_entity_registry_respects_domain(monkeypatch, domain, suffix, removed):
    entity_id = f"{domain}.station_{suffix}"
    registry = FakeEntityRegistry(
        {
            entity_id: SimpleNamespace(
                domain=domain,
                entity_id=entity_id,
                platform=init_module.DOMAIN,
                config_entry_id="entry_1",
                unique_id=f"123_{suffix}",
                name=None,
            ),
        }
    )
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry)
    entry = SimpleNamespace(entry_id="entry_1")

    init_module._async_cleanup_legacy_entity_registry(MagicMock(), entry, "123")

    assert registry.updated == []
    assert registry.removed == ([entity_id] if removed else [])


def test_platforms_include_sensor_and_binary_sensor() -> None:
    assert init_module.PLATFORMS == ["sensor", "binary_sensor", "button", "event"]


def test_setup_entry_scheduled_refresh_reschedules(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(
        init_module.er,
        "async_get",
        lambda hass: FakeEntityRegistry({}),
    )
    callbacks = []

    def fake_track(hass, callback, when):
        callbacks.append(callback)
        return lambda: None

    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", fake_track)
    monkeypatch.setattr(init_module, "async_track_time_interval", lambda *args: lambda: None)
    monkeypatch.setattr(init_module.dt_util, "as_utc", lambda value: value)
    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        unique_id="station_1",
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )

    assert asyncio.run(init_module.async_setup_entry(hass, _as_hub(entry))) is True
    coordinator = next(iter(entry.runtime_data.stations.values())).coordinator
    asyncio.run(callbacks[0](datetime(2026, 1, 1)))

    assert coordinator.refresh_calls == 1
    assert len(callbacks) == 2


def test_scheduled_refresh_does_not_rearm_after_unload(monkeypatch) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingCoordinator(FakeCoordinator):
        async def async_request_refresh(self) -> None:
            self.refresh_calls += 1
            started.set()
            await release.wait()

    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", BlockingCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", BlockingCoordinator)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))
    callbacks = []

    def fake_track(hass, callback, when):
        callbacks.append(callback)
        return lambda: None

    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", fake_track)
    monkeypatch.setattr(init_module.dt_util, "as_utc", lambda value: value)
    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        unique_id="station_1",
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )

    async def run_race() -> None:
        assert await init_module.async_setup_entry(hass, _as_hub(entry)) is True
        refresh = asyncio.create_task(callbacks[0](datetime(2026, 1, 1)))
        await started.wait()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        assert await init_module.async_unload_entry(hass, entry)
        release.set()
        await refresh

    asyncio.run(run_race())

    assert len(callbacks) == 1


def test_old_scheduled_refresh_does_not_overwrite_reload_listener(monkeypatch) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingCoordinator(FakeCoordinator):
        async def async_request_refresh(self) -> None:
            self.refresh_calls += 1
            started.set()
            await release.wait()

    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", BlockingCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", BlockingCoordinator)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))
    callbacks = []

    def fake_track(hass, callback, when):
        callbacks.append(callback)
        return lambda: None

    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", fake_track)
    monkeypatch.setattr(init_module.dt_util, "as_utc", lambda value: value)
    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        unique_id="station_1",
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )
    replacement = FakeCoordinator()
    replacement_listener = MagicMock()

    async def run_race() -> None:
        assert await init_module.async_setup_entry(hass, _as_hub(entry)) is True
        refresh = asyncio.create_task(callbacks[0](datetime(2026, 1, 1)))
        await started.wait()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        assert await init_module.async_unload_entry(hass, entry)
        hass.data[init_module.DOMAIN][entry.entry_id] = {
            "coordinator": replacement,
            "listener": replacement_listener,
        }
        release.set()
        await refresh

    asyncio.run(run_race())

    assert len(callbacks) == 1
    assert hass.data[init_module.DOMAIN][entry.entry_id]["listener"] is replacement_listener


def test_setup_entry_returns_false_when_cron_schedule_fails(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(init_module, "get_next_run_time", MagicMock(side_effect=ValueError("bad")))
    monkeypatch.setattr(init_module, "async_track_time_interval", lambda *args: lambda: None)
    hass, _ = _build_hass_with_services()
    hass.data = {}
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        unique_id="station_1",
        options={},
    )

    with pytest.raises(ValueError, match="bad"):
        asyncio.run(init_module.async_setup_entry(hass, _as_hub(entry)))
    assert "entry_1" not in hass.data.get(init_module.DOMAIN, {})


def test_setup_entry_runs_refresh_in_background(monkeypatch) -> None:
    created = []

    class DelayedCoordinator(FakeCoordinator):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.refresh_started = asyncio.Event()
            self.release_refresh = asyncio.Event()
            created.append(self)

        async def async_refresh(self) -> None:
            self.refresh_started.set()
            await self.release_refresh.wait()
            await super().async_refresh()

    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", DelayedCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", DelayedCoordinator)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", lambda *args: lambda: None)
    monkeypatch.setattr(init_module, "async_track_time_interval", lambda *args: lambda: None)
    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        unique_id="station_1",
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )

    async def run_setup() -> None:
        assert await init_module.async_setup_entry(hass, _as_hub(entry)) is True
        await created[0].refresh_started.wait()
        created[0].release_refresh.set()

    asyncio.run(run_setup())

    assert created[0].last_update_success is True
    assert created[0].shutdown_calls == 0


def test_refresh_listener_creates_station_not_found_issue(monkeypatch) -> None:
    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: datetime(2026, 1, 1))
    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", lambda *args: lambda: None)
    monkeypatch.setattr(init_module, "async_track_time_interval", lambda *args: lambda: None)
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))
    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        unique_id="station_1",
        data={init_module.CONF_STATION_ID: "123"},
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )

    async def run_setup_and_unload() -> None:
        assert await init_module.async_setup_entry(hass, _as_hub(entry)) is True
        station = next(iter(entry.runtime_data.stations.values()))
        coordinator = station.coordinator
        assert station.listener is not None
        assert station.coordinator_listener is not None
        assert station.initial_refresh_task is not None
        init_module.issue_registry.async_create_issue.reset_mock()
        init_module.issue_registry.async_delete_issue.reset_mock()
        coordinator.station_not_found = False
        coordinator.last_update_success = False
        coordinator._listeners[0]()
        init_module.issue_registry.async_create_issue.assert_not_called()
        init_module.issue_registry.async_delete_issue.assert_not_called()
        coordinator.station_not_found = True
        coordinator._listeners[0]()
        init_module.issue_registry.async_create_issue.assert_called_once()
        coordinator.station_not_found = False
        coordinator.last_update_success = True
        coordinator._listeners[0]()
        init_module.issue_registry.async_delete_issue.assert_called_once_with(
            hass, init_module.DOMAIN, "station_not_found_123"
        )
        assert await init_module.async_unload_entry(hass, entry) is True
        assert not hasattr(entry, "runtime_data")

    asyncio.run(run_setup_and_unload())


def test_initial_refresh_returns_when_stopped_before_first_attempt() -> None:
    coordinator = FakeCoordinator()
    stop_event = asyncio.Event()
    stop_event.set()

    asyncio.run(
        init_module._async_initial_refresh(
            MagicMock(),
            SimpleNamespace(coordinator=coordinator, subentry_id="sub", station_id="123"),
            SimpleNamespace(title="Stopped"),
            stop_event,
        )
    )

    assert coordinator.refresh_calls == 0


def test_wait_for_task_handles_cancellation_after_task_finishes(monkeypatch) -> None:
    async def run_wait() -> None:
        task = asyncio.create_task(asyncio.sleep(0))
        await task

        def cancel_completed_wait(task_arg):
            assert task_arg is task
            assert task_arg.done()
            cancelled_wait = asyncio.get_running_loop().create_future()
            cancelled_wait.cancel()
            return cancelled_wait

        monkeypatch.setattr(init_module.asyncio, "shield", cancel_completed_wait)
        await init_module._async_wait_for_task(task)

    asyncio.run(run_wait())


def test_wait_for_task_survives_cancellation_while_task_is_running() -> None:
    async def run_wait() -> None:
        release_task = asyncio.Event()
        task = asyncio.create_task(release_task.wait())
        waiter = asyncio.create_task(init_module._async_wait_for_task(task))
        await asyncio.sleep(0)

        waiter.cancel()
        await asyncio.sleep(0)
        assert not waiter.done()
        assert not task.cancelled()

        release_task.set()
        await waiter
        assert task.done()

    asyncio.run(run_wait())


def test_release_stations_handles_absent_listeners() -> None:
    coordinator = FakeCoordinator()
    stations = {"sub": init_module.StationRuntimeData("sub", "123", coordinator)}
    asyncio.run(init_module._async_release_stations(stations))
    assert stations == {}
    assert coordinator.shutdown_calls == 1


def test_unload_migrated_entry_does_not_unload_platforms() -> None:
    hass, _ = _build_hass_with_services()
    entry = SimpleNamespace(data={init_module.CONF_MIGRATED_TO_HUB: True})
    assert asyncio.run(init_module.async_unload_entry(hass, entry)) is True
    hass.config_entries.async_unload_platforms.assert_not_called()


def test_initial_refresh_retries_after_transient_failure(monkeypatch) -> None:
    class RetryingCoordinator(FakeCoordinator):
        async def async_refresh(self) -> None:
            self.refresh_calls += 1
            if self.refresh_calls == 1:
                self.last_update_success = False
                return
            self.last_update_success = True

    coordinator = RetryingCoordinator()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        data={init_module.CONF_STATION_ID: "123"},
    )
    hass = MagicMock()
    stop_event = asyncio.Event()
    wait_calls = []

    async def timeout_once(awaitable, timeout):
        wait_calls.append(timeout)
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(init_module.asyncio, "wait_for", timeout_once)

    asyncio.run(
        init_module._async_initial_refresh(
            hass,
            SimpleNamespace(coordinator=coordinator, subentry_id="sub", station_id="123"),
            entry,
            stop_event,
        )
    )

    assert coordinator.refresh_calls == 2
    assert wait_calls == [init_module.INITIAL_REFRESH_RETRY_INTERVAL.total_seconds()]


def test_initial_refresh_logs_unexpected_error_then_recovers(monkeypatch, caplog) -> None:
    class ErrorCoordinator(FakeCoordinator):
        async def async_refresh(self) -> None:
            self.refresh_calls += 1
            if self.refresh_calls == 1:
                raise RuntimeError("boom")
            self.last_update_success = True

    coordinator = ErrorCoordinator()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        data={init_module.CONF_STATION_ID: "123"},
    )
    wait_calls = []

    async def timeout_once(awaitable, timeout):
        wait_calls.append(timeout)
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(init_module.asyncio, "wait_for", timeout_once)

    asyncio.run(
        init_module._async_initial_refresh(
            MagicMock(),
            SimpleNamespace(coordinator=coordinator, subentry_id="sub", station_id="123"),
            entry,
            asyncio.Event(),
        )
    )

    assert coordinator.refresh_calls == 2
    assert wait_calls == [init_module.INITIAL_REFRESH_RETRY_INTERVAL.total_seconds()]
    assert "Initial refresh failed for station 123" in caplog.messages


def test_initial_refresh_propagates_cancellation() -> None:
    class BlockingCoordinator(FakeCoordinator):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()

        async def async_refresh(self) -> None:
            self.started.set()
            await asyncio.Event().wait()

    async def run_refresh() -> asyncio.Task[None]:
        coordinator = BlockingCoordinator()
        entry = SimpleNamespace(entry_id="entry_1", title="Test Station")
        task = asyncio.create_task(
            init_module._async_initial_refresh(
                MagicMock(),
                SimpleNamespace(coordinator=coordinator, subentry_id="sub", station_id="123"),
                entry,
                asyncio.Event(),
            )
        )
        await coordinator.started.wait()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return task

    assert asyncio.run(run_refresh()).cancelled()


def test_station_not_found_creates_issue_and_success_deletes_it() -> None:
    class NotFoundCoordinator(FakeCoordinator):
        def __init__(self):
            super().__init__()
            self.not_found = True

        async def async_refresh(self) -> None:
            self.station_not_found = self.not_found
            self.last_update_success = not self.not_found

    coordinator = NotFoundCoordinator()
    entry = SimpleNamespace(
        entry_id="entry_1",
        title="Test Station",
        data={init_module.CONF_STATION_ID: "123"},
    )
    entry.subentries = {"sub": SimpleNamespace(title="Test Station")}
    hass = MagicMock()
    issue_registry = init_module.issue_registry
    issue_registry.async_create_issue.reset_mock()
    issue_registry.async_delete_issue.reset_mock()

    asyncio.run(
        init_module._async_initial_refresh(
            hass,
            SimpleNamespace(coordinator=coordinator, subentry_id="sub", station_id="123"),
            entry,
            asyncio.Event(),
        )
    )

    issue_registry.async_create_issue.assert_called_once()
    assert issue_registry.async_create_issue.call_args.kwargs["translation_key"] == (
        init_module.STATION_NOT_FOUND_ISSUE
    )

    coordinator.not_found = False
    asyncio.run(
        init_module._async_initial_refresh(
            hass,
            SimpleNamespace(coordinator=coordinator, subentry_id="sub", station_id="123"),
            entry,
            asyncio.Event(),
        )
    )
    issue_registry.async_delete_issue.assert_called_once_with(
        hass, init_module.DOMAIN, "station_not_found_sub"
    )


def test_unload_entry_cancels_initial_refresh_task() -> None:
    async def run_unload() -> asyncio.Task[None]:
        hass, _ = _build_hass_with_services()
        coordinator = FakeCoordinator()
        pending_task = asyncio.create_task(asyncio.Event().wait())
        hass.data = {
            init_module.DOMAIN: {
                init_module._CSV_MANAGER: coordinator.csv_manager,
                init_module._CSV_UPDATE_LISTENER: MagicMock(),
                "entry_1": {
                    "listener": MagicMock(),
                    "coordinator": coordinator,
                    "initial_refresh_task": pending_task,
                },
                services_module._SERVICES_REGISTERED: (
                    services_module.SERVICE_FORCE_CSV_UPDATE,
                    services_module.SERVICE_CLEAR_CACHE,
                    services_module.SERVICE_COMPARE_STATIONS,
                    services_module.SERVICE_REFRESH_PRICES,
                    services_module.SERVICE_SEARCH_REGISTRY,
                ),
            },
        }
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        entry = SimpleNamespace(
            entry_id="entry_1",
            data={},
            runtime_data=init_module.OsservaprezziRuntimeData(
                stations={
                    "sub": init_module.StationRuntimeData(
                        "sub",
                        "123",
                        coordinator,
                        listener=hass.data[init_module.DOMAIN]["entry_1"]["listener"],
                        initial_refresh_task=pending_task,
                    )
                }
            ),
        )

        assert await init_module.async_unload_entry(hass, entry) is True
        return pending_task

    pending_task = asyncio.run(run_unload())
    assert pending_task.cancelled()


@pytest.mark.parametrize(
    ("data", "options", "cron", "invalid"),
    [
        ({}, {}, None, False),
        ({}, {"update_time": "07:30"}, "30 7 * * *", False),
        ({"update_time": "07:15:00"}, {}, "15 7 * * *", False),
        ({"update_time": "06:00"}, {"update_time": "07:15:00"}, "15 7 * * *", False),
        ({}, {"update_time": "7:15"}, "15 7 * * *", False),
        ({}, {"update_time": " 07:15 "}, "15 7 * * *", False),
        ({}, {"update_time": "24:00"}, None, True),
        ({}, {"update_time": "07:60"}, None, True),
        ({}, {"update_time": "07:30:60"}, None, True),
        ({}, {"update_time": None}, None, True),
        ({"update_time": "bad"}, {"cron_expression": "0 6 * * *"}, "0 6 * * *", False),
        ({"cron_expression": "0 6 * * *"}, {"update_time": "bad"}, None, False),
    ],
)
def test_migrate_entry_version_one_schedule(monkeypatch, caplog, data, options, cron, invalid):
    hass = MagicMock()
    entry = SimpleNamespace(
        version=1,
        entry_id="old",
        data={"station_id": "123", "config_type": "station", **data},
        options=options,
        title="Station",
        subentries={},
    )

    def update(entry, **kwargs):
        for key, value in kwargs.items():
            setattr(entry, key, value)

    hass.config_entries.async_update_entry.side_effect = update
    monkeypatch.setattr(
        init_module,
        "Store",
        MagicMock(
            return_value=MagicMock(
                async_load=AsyncMock(return_value=None),
            )
        ),
    )

    assert asyncio.run(init_module.async_migrate_entry(hass, entry)) is True
    hass.config_entries.async_update_entry.assert_any_call(
        entry,
        data={"station_id": "123", **{k: v for k, v in data.items() if k != "update_time"}},
        options={} if cron is None else {"cron_expression": cron},
        version=2,
    )
    subentry = hass.config_entries.async_add_subentry.call_args.args[1]
    assert subentry.data.get("cron_expression") == data.get("cron_expression", cron)
    assert "update_time" not in subentry.data
    assert ("Ignoring invalid legacy update_time" in caplog.text) is invalid


@pytest.mark.parametrize("data", [{}, {"station_id": True}, {"station_id": "  "}])
def test_migrate_entry_version_two_rejects_invalid_station_id(caplog, data):
    hass = MagicMock()
    entry = SimpleNamespace(version=2, entry_id="old", data=data)

    assert asyncio.run(init_module.async_migrate_entry(hass, entry)) is False
    hass.config_entries.async_update_entry.assert_not_called()
    assert "has no valid station ID and cannot be migrated automatically" in caplog.text


def test_migrate_entry_current_version_is_noop() -> None:
    hass = MagicMock()
    entry = SimpleNamespace(version=3, data={})

    assert asyncio.run(init_module.async_migrate_entry(hass, entry)) is True
    hass.config_entries.async_update_entry.assert_not_called()


def test_unload_entry_releases_station_and_keeps_services() -> None:
    hass, _ = _build_hass_with_services()
    listener = MagicMock()
    coordinator = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            init_module._CSV_MANAGER: coordinator.csv_manager,
            init_module._CSV_UPDATE_LISTENER: MagicMock(),
            services_module._SERVICES_REGISTERED: (
                services_module.SERVICE_FORCE_CSV_UPDATE,
                services_module.SERVICE_CLEAR_CACHE,
                services_module.SERVICE_COMPARE_STATIONS,
                services_module.SERVICE_REFRESH_PRICES,
                services_module.SERVICE_SEARCH_REGISTRY,
            ),
        },
    }
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    entry = SimpleNamespace(
        entry_id="entry_1",
        data={},
        runtime_data=init_module.OsservaprezziRuntimeData(
            stations={
                "sub": init_module.StationRuntimeData(
                    "sub", "123", coordinator, listener=locals().get("listener")
                )
            }
        ),
    )

    assert asyncio.run(init_module.async_unload_entry(hass, entry)) is True
    listener.assert_called_once()
    assert coordinator.shutdown_calls == 1
    hass.services.async_remove.assert_not_called()
    assert services_module._SERVICES_REGISTERED in hass.data[init_module.DOMAIN]


def test_unload_entry_returns_false_without_cleanup() -> None:
    hass, _ = _build_hass_with_services()
    listener = MagicMock()
    coordinator = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {"entry_1": {"listener": listener, "coordinator": coordinator}}
    }
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)
    entry = SimpleNamespace(
        entry_id="entry_1",
        data={},
        runtime_data=init_module.OsservaprezziRuntimeData(
            stations={
                "sub": init_module.StationRuntimeData(
                    "sub", "123", coordinator, listener=locals().get("listener")
                )
            }
        ),
    )

    assert asyncio.run(init_module.async_unload_entry(hass, entry)) is False
    assert "entry_1" in hass.data[init_module.DOMAIN]
    listener.assert_not_called()
    assert coordinator.shutdown_calls == 0


def test_unload_entry_handles_absent_optional_listeners() -> None:
    hass, _ = _build_hass_with_services()
    hass.data = {}
    coordinator = FakeCoordinator()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    entry = SimpleNamespace(
        entry_id="entry_1",
        data={},
        runtime_data=init_module.OsservaprezziRuntimeData(
            stations={
                "sub": init_module.StationRuntimeData(
                    "sub", "123", coordinator, listener=locals().get("listener")
                )
            }
        ),
    )

    assert asyncio.run(init_module.async_unload_entry(hass, entry)) is True
    assert not hasattr(entry, "runtime_data")
    assert coordinator.shutdown_calls == 1


def test_failed_unload_keeps_running_initial_refresh() -> None:
    async def run_unload() -> None:
        hass, _ = _build_hass_with_services()
        coordinator = FakeCoordinator()
        task = asyncio.create_task(asyncio.Event().wait())
        station = init_module.StationRuntimeData(
            "sub", "123", coordinator, initial_refresh_task=task
        )
        entry = SimpleNamespace(
            entry_id="entry_1",
            data={},
            runtime_data=init_module.OsservaprezziRuntimeData({"sub": station}),
        )
        hass.data = {init_module.DOMAIN: {"entry_1": {"stations": entry.runtime_data.stations}}}
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)
        assert await init_module.async_unload_entry(hass, entry) is False
        assert not task.done()
        assert coordinator.shutdown_calls == 0
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(run_unload())


def test_remove_entry_deletes_station_not_found_issue() -> None:
    hass = MagicMock()
    entry = SimpleNamespace(
        entry_id="entry_1", subentries={"sub": SimpleNamespace(subentry_id="sub")}
    )
    init_module.issue_registry.async_delete_issue.reset_mock()

    asyncio.run(init_module.async_remove_entry(hass, entry))

    init_module.issue_registry.async_delete_issue.assert_called_once_with(
        hass,
        init_module.DOMAIN,
        "station_not_found_sub",
    )


def test_reload_entry_delegates_to_config_entries() -> None:
    hass = MagicMock()
    hass.config_entries.async_reload = AsyncMock()
    entry = SimpleNamespace(entry_id="entry_1", title="Test Station")

    asyncio.run(init_module.async_reload_entry(hass, entry))

    hass.config_entries.async_reload.assert_awaited_once_with("entry_1")


@pytest.mark.parametrize("cached", [False, True])
def test_refresh_service_reports_coordinator_failure_without_exception(monkeypatch, cached):
    class UnsuccessfulCoordinator(FakeCoordinator):
        async def async_request_refresh(self):
            self.refresh_calls += 1
            self.last_update_success = cached
            self.last_refresh_from_cache = cached

    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", FakeCoordinator)
    hass, registered = _build_hass_with_services()
    failed = UnsuccessfulCoordinator()
    successful = FakeCoordinator()
    hass.data = {
        init_module.DOMAIN: {
            "failed": {"coordinator": failed},
            "successful": {"coordinator": successful},
        }
    }
    init_module._async_register_services(hass)
    with pytest.raises(services_module.HomeAssistantError, match="1 station refresh") as error:
        asyncio.run(registered[services_module.SERVICE_REFRESH_PRICES](SimpleNamespace(data={})))
    assert error.value.translation_key == "station_refresh_failed"
    assert successful.refresh_calls == 1


def test_stale_cleanup_detaches_orphaned_devices(monkeypatch) -> None:
    hass = MagicMock()
    entry = SimpleNamespace(
        options={}, entry_id="entry_1", data={init_module.CONF_STATION_ID: "200"}
    )
    entity_registry = SimpleNamespace(
        entities={},
        async_remove=MagicMock(),
        async_update_entity=MagicMock(),
    )
    device_registry = SimpleNamespace(
        async_update_device=MagicMock(),
        async_remove_device=MagicMock(),
    )
    orphaned = SimpleNamespace(
        id="dev_old",
        identifiers={(init_module.DOMAIN, "100")},
        config_entries={entry.entry_id},
    )
    current = SimpleNamespace(id="dev_new", identifiers={(init_module.DOMAIN, "200")})
    other = SimpleNamespace(id="dev_other", identifiers={("other_domain", "100")})

    monkeypatch.setattr(init_module.er, "async_get", lambda _hass: entity_registry)
    monkeypatch.setattr(
        init_module.dr,
        "async_entries_for_config_entry",
        lambda _reg, _entry_id: [orphaned, current, other],
    )

    entry.subentries = {"sub": SimpleNamespace(subentry_type="station", data=entry.data)}
    init_module._async_cleanup_stale_registry(hass, entry, device_registry, "dev_hub")

    device_registry.async_update_device.assert_called_once_with(
        "dev_old", remove_config_entry_id="entry_1"
    )
    device_registry.async_remove_device.assert_not_called()


def test_initial_refresh_continues_when_last_refresh_from_cache(monkeypatch) -> None:
    hass = MagicMock()
    entry = SimpleNamespace(
        entry_id="entry_1", title="Station 1", data={init_module.CONF_STATION_ID: "1"}
    )
    stop_event = asyncio.Event()
    calls = 0

    class CacheFallbackCoordinator:
        station_not_found = False
        last_update_success = True
        last_refresh_from_cache = True

        async def async_refresh(self) -> None:
            nonlocal calls
            calls += 1
            if calls >= 2:
                self.last_refresh_from_cache = False

    monkeypatch.setattr(
        init_module, "INITIAL_REFRESH_RETRY_INTERVAL", init_module.timedelta(seconds=0)
    )
    station = SimpleNamespace(
        coordinator=CacheFallbackCoordinator(), subentry_id="sub", station_id="123"
    )
    asyncio.run(init_module._async_initial_refresh(hass, station, entry, stop_event))
    assert calls == 2
    assert stop_event.is_set()


def test_cleanup_moves_market_summary_to_hub(monkeypatch) -> None:
    entry = SimpleNamespace(options={}, entry_id="entry", data={init_module.CONF_STATION_ID: "1"})
    entities = {
        key: SimpleNamespace(
            platform=init_module.DOMAIN,
            config_entry_id="entry",
            unique_id=key,
            domain="sensor",
            config_subentry_id=None,
            entity_id="sensor." + key,
        )
        for key in ("market_cheapest_benzina", "market_average_benzina")
    }
    registry = SimpleNamespace(
        entities=entities, async_remove=MagicMock(), async_update_entity=MagicMock()
    )
    devices = MagicMock()
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry)
    monkeypatch.setattr(
        init_module.dr,
        "async_entries_for_config_entry",
        lambda *args: [
            SimpleNamespace(id="market", identifiers={(init_module.DOMAIN, "market_summary")}),
            SimpleNamespace(
                id="hub_device", identifiers={(init_module.DOMAIN, init_module.HUB_UNIQUE_ID)}
            ),
        ],
    )
    monkeypatch.setattr(
        init_module.er, "async_entries_for_device", MagicMock(return_value=entities.values())
    )
    entry.subentries = {"sub": SimpleNamespace(subentry_type="station", data=entry.data)}
    init_module._async_cleanup_stale_registry(MagicMock(), entry, devices, "hub_device")
    registry.async_remove.assert_not_called()
    for entity in entities.values():
        registry.async_update_entity.assert_any_call(entity.entity_id, device_id="hub_device")
    devices.async_update_device.assert_not_called()
    devices.async_remove_device.assert_called_once_with("market")


@pytest.mark.parametrize(
    (
        "first",
        "duplicate",
        "hub_loaded",
        "cache_error",
        "missing_device",
        "cache_state",
        "missing_market",
    ),
    [
        (True, False, True, False, False, "existing", False),
        (False, False, False, False, False, "absent", False),
        (False, True, True, True, False, "absent", False),
        (False, False, True, False, True, "copied", True),
        (True, False, True, False, False, "write_failed", False),
    ],
)
def test_migration_consolidates_station_entry(
    monkeypatch,
    first,
    duplicate,
    hub_loaded,
    cache_error,
    missing_device,
    cache_state,
    missing_market,
):
    station = SimpleNamespace(
        entry_id="old",
        version=2,
        title="Station",
        unique_id="station_123",
        data={"station_id": "123", "tracked_fuels": ["Benzina"]},
        options={"cron_expression": "0 6 * * *", "price_stale_hours": 48},
        subentries={},
    )
    if first:
        station.options[init_module.CONF_TRACKED_SERVICE_MODES] = ["servito", "self"]
    elif not duplicate:
        station.options = {
            init_module.CONF_CRON_EXPRESSION: init_module.DEFAULT_CRON_EXPRESSION,
            init_module.CONF_PRICE_STALE_HOURS: init_module.DEFAULT_PRICE_STALE_HOURS,
            init_module.CONF_TRACKED_FUELS: [],
            init_module.CONF_TRACKED_SERVICE_MODES: [],
        }
    existing_subentry = init_module.ConfigSubentry(
        data={"station_id": "123"}, title="Station", unique_id="123", subentry_type="station"
    )
    hub = (
        station
        if first
        else SimpleNamespace(
            entry_id="hub",
            unique_id="hub",
            state=init_module.ConfigEntryState.LOADED
            if hub_loaded
            else init_module.ConfigEntryState.NOT_LOADED,
            subentries={"existing": existing_subentry} if duplicate else {},
        )
    )
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [station] if first else [hub, station]
    hass.config_entries.async_remove = AsyncMock(return_value=True)
    hass.async_create_task.side_effect = lambda coroutine: asyncio.create_task(coroutine)

    def update(entry, **kwargs):
        for key, value in kwargs.items():
            setattr(entry, key, value)

    hass.config_entries.async_update_entry.side_effect = update
    hass.config_entries.async_add_subentry.side_effect = lambda entry, sub: entry.subentries.update(
        {sub.subentry_id: sub}
    )
    old_store = MagicMock(
        async_load=AsyncMock(
            side_effect=RuntimeError("cache") if cache_error else None,
            return_value=None if cache_state == "absent" else {"cached": True},
        ),
        async_remove=AsyncMock(),
    )
    station_store = MagicMock(
        async_load=AsyncMock(
            side_effect={
                "absent": [],
                "existing": [{"newer": True}],
                "copied": [None, {"cached": True}],
                "write_failed": [None, None],
            }[cache_state]
        ),
        async_save=AsyncMock(),
    )
    monkeypatch.setattr(init_module, "Store", MagicMock(side_effect=[old_store, station_store]))
    registry = MagicMock()
    entity = SimpleNamespace(
        unique_id="123_Benzina_self", entity_id="sensor.test", domain="sensor", name=None
    )
    summary = SimpleNamespace(unique_id="market_cheapest_benzina", entity_id="sensor.summary")
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: registry, raising=False)
    monkeypatch.setattr(
        init_module.er,
        "async_entries_for_config_entry",
        lambda reg, eid: [entity, summary],
        raising=False,
    )
    device = SimpleNamespace(
        id="device",
        identifiers={(init_module.DOMAIN, "123")},
        config_entries={"old"},
    )
    market = SimpleNamespace(
        id="market",
        identifiers={(init_module.DOMAIN, "market_summary")},
        config_entries={"old"},
    )
    devices = MagicMock()
    entry_devices = ([] if missing_device else [device]) + ([] if missing_market else [market])
    monkeypatch.setattr(init_module.dr, "async_get", lambda hass: devices, raising=False)
    monkeypatch.setattr(
        init_module.dr,
        "async_entries_for_config_entry",
        lambda reg, eid: entry_devices,
        raising=False,
    )

    async def migrate():
        assert await init_module.async_migrate_entry(hass, station)
        await asyncio.sleep(0)

    asyncio.run(migrate())
    assert station.version == 3
    subentry = next(iter(hub.subentries.values()))
    if first:
        assert station.unique_id == "hub"
        assert subentry.data == {
            "station_id": "123",
            "tracked_fuels": ["Benzina"],
            "cron_expression": "0 6 * * *",
            "price_stale_hours": 48,
            "tracked_service_modes": ["served", "self"],
        }
    else:
        assert subentry.data == {"station_id": "123"}
        assert station.data == {init_module.CONF_MIGRATED_TO_HUB: True}
        if hub_loaded:
            hass.config_entries.async_schedule_reload.assert_called_once_with(hub.entry_id)
        else:
            hass.config_entries.async_schedule_reload.assert_not_called()
        hass.config_entries.async_remove.assert_awaited_once_with("old")
    registry.async_update_entity.assert_any_call(
        "sensor.test",
        config_entry_id=hub.entry_id,
        config_subentry_id=next(iter(hub.subentries.values())).subentry_id,
    )
    if missing_device:
        devices.async_update_device.assert_not_called()
    else:
        devices.async_update_device.assert_called_once_with(
            device.id,
            add_config_entry_id=hub.entry_id,
            add_config_subentry_id=next(iter(hub.subentries.values())).subentry_id,
            remove_config_entry_id=station.entry_id,
            remove_config_subentry_id=None,
        )
    if missing_market:
        devices.async_remove_device.assert_not_called()
    else:
        devices.async_get_or_create.assert_called_once_with(
            config_entry_id=hub.entry_id, **init_module.hub_device_info()
        )
        devices.async_remove_device.assert_called_once_with("market")
    if cache_state in {"copied", "write_failed"}:
        station_store.async_save.assert_awaited_once_with({"cached": True})
    else:
        station_store.async_save.assert_not_awaited()
    if cache_state in {"copied", "existing"}:
        old_store.async_remove.assert_awaited_once()
    else:
        old_store.async_remove.assert_not_awaited()


def test_migrated_setup_does_not_reserve_resources():
    hass = MagicMock()
    entry = SimpleNamespace(data={init_module.CONF_MIGRATED_TO_HUB: True})
    assert asyncio.run(init_module.async_setup_entry(hass, entry)) is True
    assert not hass.data.setdefault.called


def test_setup_ignores_other_subentry_types(monkeypatch):
    monkeypatch.setattr(init_module, "async_track_time_interval", lambda *args: lambda: None)
    monkeypatch.setattr(init_module.er, "async_get", lambda hass: FakeEntityRegistry({}))
    hass, _ = _build_hass_with_services()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    entry = SimpleNamespace(
        entry_id="hub",
        title="Hub",
        data={},
        options={},
        subentries={"other": SimpleNamespace(subentry_type="other")},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(),
    )

    async def run():
        assert await init_module.async_setup_entry(hass, entry)
        assert entry.runtime_data.stations == {}
        assert await init_module.async_unload_entry(hass, entry)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("age", "starts_initial_refresh"),
    [(None, True), ("invalid", True), (-1, True), (5, False), (15, False), (16, True)],
)
def test_hub_setup_uses_cron_for_fresh_restored_station(monkeypatch, age, starts_initial_refresh):
    now = datetime(2026, 1, 1, tzinfo=UTC)

    class RestoringCoordinator(FakeCoordinator):
        async def async_restore(self) -> None:
            if age is not None:
                self.data = {
                    "last_update": age
                    if age == "invalid"
                    else (now - timedelta(minutes=age)).isoformat()
                }

    monkeypatch.setattr(init_module, "CarburantiDataUpdateCoordinator", RestoringCoordinator)
    monkeypatch.setattr(init_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(init_module.dt_util, "as_utc", lambda value: value)
    monkeypatch.setattr(
        init_module.dt_util,
        "parse_datetime",
        lambda value: None if value == "invalid" else datetime.fromisoformat(value),
    )
    monkeypatch.setattr(init_module, "get_next_run_time", lambda cron: now)
    cron_listener = MagicMock()
    track_cron = MagicMock(return_value=cron_listener)
    start_initial_refresh = MagicMock()
    monkeypatch.setattr(init_module, "async_track_point_in_utc_time", track_cron)
    monkeypatch.setattr(init_module, "_async_start_initial_refresh", start_initial_refresh)
    hass, _ = _build_hass_with_services()
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = _as_hub(
        SimpleNamespace(
            entry_id="entry_1",
            title="Test Station",
            unique_id="station_1",
            options={},
            async_on_unload=MagicMock(),
            add_update_listener=MagicMock(return_value=lambda: None),
        )
    )

    assert asyncio.run(init_module.async_setup_entry(hass, entry))
    station = next(iter(entry.runtime_data.stations.values()))
    track_cron.assert_called_once()
    assert station.listener is cron_listener
    assert start_initial_refresh.call_count == int(starts_initial_refresh)
    if not starts_initial_refresh:
        assert station.initial_refresh_task is None


@pytest.mark.parametrize(
    ("identifier", "allowed"),
    [("hub", False), ("123", False), ("456", False), ("789", True)],
)
def test_remove_config_entry_device(identifier, allowed):
    entry = SimpleNamespace(
        subentries={
            "one": SimpleNamespace(subentry_type="station", data={"station_id": 123}),
            "two": SimpleNamespace(subentry_type="station", data={"station_id": "456"}),
            "other": SimpleNamespace(subentry_type="other", data={"station_id": "789"}),
        }
    )
    device = SimpleNamespace(identifiers={(init_module.DOMAIN, identifier), ("other", "123")})

    assert (
        asyncio.run(init_module.async_remove_config_entry_device(MagicMock(), entry, device))
        is allowed
    )
