"""Contract tests against a real Home Assistant instance."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import aiohttp
import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    area_registry,
    device_registry,
    entity_platform,
    floor_registry,
    issue_registry,
    label_registry,
    service,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.osservaprezzi_carburanti import async_setup
from custom_components.osservaprezzi_carburanti.const import (
    CONF_STATION_ID,
    CSV_REGISTRY_STALE_ISSUE,
    DOMAIN,
    HUB_UNIQUE_ID,
    SERVICE_CLEAR_CACHE,
    SERVICE_COMPARE_STATIONS,
    SERVICE_FORCE_CSV_UPDATE,
    SERVICE_REFRESH_PRICES,
    SERVICE_SEARCH_REGISTRY,
)
from custom_components.osservaprezzi_carburanti.csv_manager import CSVStationManager
from custom_components.osservaprezzi_carburanti.models import StationRecord
from custom_components.osservaprezzi_carburanti.runtime import DATA_KEY

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

STATION_ID = "54233"
_REAL_STORE_REMOVE = Store.async_remove


async def test_station_not_found_repair_issue_is_removed_after_refresh(
    hass: HomeAssistant,
    monkeypatch,
) -> None:
    """Report a missing station and remove the issue after it becomes available."""
    not_found = aiohttp.ClientResponseError(
        request_info=cast("Any", SimpleNamespace(real_url="https://example.test")),
        history=(),
        status=404,
        message="not found",
    )
    fetch_station_data = AsyncMock(side_effect=[not_found, _station_payload()])
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        fetch_station_data,
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(
        CSVStationManager,
        "get_station_by_id",
        lambda self, station_id: {"latitude": 41.8759, "longitude": 12.4633},
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Missing station",
        unique_id=STATION_ID,
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    repairs = issue_registry.async_get(hass)
    issue_id = f"station_not_found_{next(iter(entry.subentries))}"
    assert repairs.async_get_issue(DOMAIN, issue_id) is not None

    await next(iter(entry.runtime_data.stations.values())).coordinator.async_refresh()
    assert repairs.async_get_issue(DOMAIN, issue_id) is None

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("cancel_during", ["forward_drain", "platform_unload"])
async def test_cancelled_setup_unloads_forwarded_platforms_and_can_retry(
    hass: HomeAssistant, monkeypatch, cancel_during: str
) -> None:
    """Rollback platforms that loaded before setup was cancelled."""
    from custom_components.osservaprezzi_carburanti import binary_sensor

    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=_station_payload()),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(
        CSVStationManager,
        "get_station_by_id",
        lambda self, station_id: {"latitude": 41.8759, "longitude": 12.4633},
    )

    binary_setup_started = asyncio.Event()
    release_binary_setup = asyncio.Event()
    platform_unload_started = asyncio.Event()
    release_platform_unload = asyncio.Event()
    original_binary_setup = binary_sensor.async_setup_entry
    original_unload_platforms = hass.config_entries.async_unload_platforms

    async def blocked_binary_setup(hass, entry, async_add_entities) -> None:
        binary_setup_started.set()
        await release_binary_setup.wait()
        await original_binary_setup(hass, entry, async_add_entities)

    monkeypatch.setattr(binary_sensor, "async_setup_entry", blocked_binary_setup)

    async def delayed_unload_platforms(entry, platforms):
        if cancel_during == "platform_unload":
            platform_unload_started.set()
            await release_platform_unload.wait()
        return await original_unload_platforms(entry, platforms)

    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", delayed_unload_platforms)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Cancellation test",
        unique_id=STATION_ID,
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    setup_task = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))

    await asyncio.wait_for(binary_setup_started.wait(), timeout=10)
    sensor_entity_id = None
    for _ in range(100):
        sensor_entity_id = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{STATION_ID}_location"
        )
        if sensor_entity_id and hass.states.get(sensor_entity_id) is not None:
            break
        await asyncio.sleep(0.01)
    assert hass.states.get(sensor_entity_id) is not None

    setup_task.cancel()
    await asyncio.sleep(0)
    assert not setup_task.done()
    try:
        if cancel_during == "forward_drain":
            setup_task.cancel()
            await asyncio.sleep(0)
            release_binary_setup.set()
        else:
            release_binary_setup.set()
            await asyncio.wait_for(platform_unload_started.wait(), timeout=10)
            setup_task.cancel()
            await asyncio.sleep(0)
            release_platform_unload.set()
        with pytest.raises(asyncio.CancelledError):
            await setup_task
        await hass.async_block_till_done()
    finally:
        release_binary_setup.set()
        release_platform_unload.set()

    assert not hasattr(entry, "runtime_data")
    sensor_state = hass.states.get(sensor_entity_id)
    assert sensor_state is None or sensor_state.attributes.get("restored") is True
    owned_platforms = [
        platform
        for platform in entity_platform.async_get_platforms(hass, DOMAIN)
        if platform.config_entry is entry
    ]
    assert all(not platform.entities for platform in owned_platforms)

    monkeypatch.setattr(binary_sensor, "async_setup_entry", original_binary_setup)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(sensor_entity_id) is not None
    assert (
        sum(
            entity.config_entry_id == entry.entry_id
            and entity.unique_id == f"{STATION_ID}_Benzina_self"
            for entity in er.async_get(hass).entities.values()
        )
        == 1
    )
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_cancelled_restore_keeps_resources_owned_by_concurrent_setup(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Keep the shared registry while another entry is awaiting storage."""
    from homeassistant.setup import async_setup_component

    from custom_components.osservaprezzi_carburanti.coordinator import (
        CarburantiDataUpdateCoordinator,
    )

    assert await async_setup_component(hass, DOMAIN, {})
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=_station_payload()),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)

    def make_entry(station_id: str) -> MockConfigEntry:
        return MockConfigEntry(
            domain=DOMAIN,
            version=3,
            unique_id=f"hub_{station_id}",
            data={},
            subentries_data=[
                {
                    "data": {CONF_STATION_ID: station_id},
                    "subentry_type": "station",
                    "title": station_id,
                    "unique_id": station_id,
                }
            ],
        )

    pending = make_entry(STATION_ID)
    cancelled = make_entry("54234")
    for entry in (pending, cancelled):
        entry.add_to_hass(hass)
    started = {station_id: asyncio.Event() for station_id in (STATION_ID, "54234")}
    release_restore = asyncio.Event()
    original_restore = CarburantiDataUpdateCoordinator.async_restore

    async def blocked_restore(self: CarburantiDataUpdateCoordinator) -> None:
        started[self.station_id].set()
        await release_restore.wait()
        await original_restore(self)

    monkeypatch.setattr(CarburantiDataUpdateCoordinator, "async_restore", blocked_restore)
    pending_task = hass.async_create_task(hass.config_entries.async_setup(pending.entry_id))
    await asyncio.wait_for(started[STATION_ID].wait(), timeout=10)
    manager = hass.data[DATA_KEY].csv_manager
    timer = hass.data[DATA_KEY].csv_update_listener
    cancelled_task = hass.async_create_task(hass.config_entries.async_setup(cancelled.entry_id))
    try:
        await asyncio.wait_for(started["54234"].wait(), timeout=10)
        with pytest.raises(HomeAssistantError, match="No matching active"):
            await hass.services.async_call(
                DOMAIN, SERVICE_REFRESH_PRICES, {}, blocking=True, return_response=True
            )
        cancelled_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled_task
        assert not hasattr(cancelled, "runtime_data")
        assert hass.data[DATA_KEY].csv_manager is manager
        assert hass.data[DATA_KEY].csv_update_listener is timer
    finally:
        if not cancelled_task.done():
            cancelled_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled_task
        release_restore.set()
        assert await pending_task
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(pending.entry_id)
    assert hass.data[DATA_KEY].csv_manager is None
    assert hass.data[DATA_KEY].csv_update_listener is None


async def test_cache_services_work_without_active_entries(hass: HomeAssistant, monkeypatch) -> None:
    """Allow shared registry cache actions even when no config entries are loaded."""
    update_mock = AsyncMock(return_value=True)
    clear_mock = AsyncMock(return_value=True)
    init_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(CSVStationManager, "async_update_csv_data", update_mock)
    monkeypatch.setattr(CSVStationManager, "async_clear_cache", clear_mock)
    monkeypatch.setattr(CSVStationManager, "async_initialize", init_mock)
    assert await async_setup(hass, {})

    repairs = issue_registry.async_get(hass)
    for service_name, operation in (
        (SERVICE_FORCE_CSV_UPDATE, update_mock),
        (SERVICE_CLEAR_CACHE, init_mock),
    ):
        issue_registry.async_create_issue(
            hass,
            DOMAIN,
            CSV_REGISTRY_STALE_ISSUE,
            is_fixable=False,
            severity=issue_registry.IssueSeverity.WARNING,
            translation_key=CSV_REGISTRY_STALE_ISSUE,
        )
        operation.return_value = False
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(DOMAIN, service_name, {}, blocking=True)
        assert repairs.async_get_issue(DOMAIN, CSV_REGISTRY_STALE_ISSUE) is not None

        operation.return_value = True
        await hass.services.async_call(DOMAIN, service_name, {}, blocking=True)
        assert repairs.async_get_issue(DOMAIN, CSV_REGISTRY_STALE_ISSUE) is None

    update_mock.assert_awaited_with(force_update=True)
    assert update_mock.await_count == clear_mock.await_count == init_mock.await_count == 2


def _station_payload(station_id: str = STATION_ID) -> dict[str, Any]:
    """Return deterministic upstream data with every representative platform."""
    return {
        "id": int(station_id),
        "name": "UNION - BORGHESANO LUCCHESE",
        "nomeImpianto": "UNION - BORGHESANO LUCCHESE",
        "address": "BORGHESANO LUCCHESE 2 - 00146 ROMA (RM)",
        "brand": "PompeBianche",
        "company": "UNION GESTIONI SRL",
        "fuels": [
            {
                "price": 1.798,
                "name": "Benzina",
                "fuelId": 1,
                "isSelf": True,
                "serviceAreaId": int(station_id),
                "insertDate": "2026-06-06T18:15:30Z",
                "validityDate": "2026-06-06T18:24:29Z",
            }
        ],
        "services": [{"id": 1}],
        "orariapertura": [
            {
                "giornoSettimanaId": weekday,
                "flagH24": True,
                "flagChiusura": False,
                "flagNonComunicato": False,
                "flagOrarioContinuato": False,
            }
            for weekday in range(1, 9)
        ],
    }


async def test_config_entry_lifecycle_and_services(hass: HomeAssistant, monkeypatch) -> None:
    """Exercise setup, entities, services, reload, and final unload in real HA."""
    fetch_station_data = AsyncMock(
        side_effect=lambda hass, station_id, *, max_wait=None: _station_payload(station_id)
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        fetch_station_data,
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: False)
    monkeypatch.setattr(CSVStationManager, "async_initialize", AsyncMock(return_value=True))
    monkeypatch.setattr(
        CSVStationManager,
        "get_station_by_id",
        lambda self, station_id: {
            "id": station_id,
            "latitude": 41.8759,
            "longitude": 12.4633,
            "operator": "UNION GESTIONI SRL",
            "station_type": "Stradale",
            "municipality": "Roma",
            "province": "RM",
        },
    )
    monkeypatch.setattr(CSVStationManager, "async_update_csv_data", AsyncMock(return_value=True))
    monkeypatch.setattr(CSVStationManager, "async_save_cached_data", AsyncMock(return_value=True))
    monkeypatch.setattr(CSVStationManager, "async_clear_cache", AsyncMock(return_value=True))

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="UNION - BORGHESANO LUCCHESE",
        unique_id=STATION_ID,
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    price_entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_Benzina_self")
    open_entity_id = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{STATION_ID}_open_closed"
    )
    service_entity_id = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{STATION_ID}_service_1"
    )
    assert price_entity_id is not None
    assert hass.states.get(price_entity_id).state == "1.798"
    assert hass.states.get(price_entity_id).attributes["min_30d"] == 1.798
    assert open_entity_id is not None
    assert hass.states.get(open_entity_id).state == "on"
    assert service_entity_id is not None
    service_entry = registry.async_get(service_entity_id)
    assert service_entry is not None
    assert service_entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION

    coordinator = next(iter(entry.runtime_data.stations.values())).coordinator
    refreshed_data = deepcopy(coordinator.data)
    refreshed_data["fuels"]["Benzina_self"]["price_history"] = [
        {"date": refreshed_data["last_update"][:10], "price": 1.7}
    ]
    refreshed_data["fuels"]["Gasolio_self"] = {
        "price": 1.689,
        "last_update": "2026-06-06T18:15:30Z",
        "validity_date": "2026-06-06T18:24:29Z",
    }
    refreshed_data["station_info"]["phoneNumber"] = "+39 06 000000"
    refreshed_data["services"].append({"id": 8})
    coordinator.async_set_updated_data(refreshed_data)
    await hass.async_block_till_done()
    gasolio_entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_Gasolio_self")
    phone_entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{STATION_ID}_phoneNumber")
    wifi_entity_id = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{STATION_ID}_service_8"
    )
    assert hass.states.get(price_entity_id).attributes["min_30d"] == 1.7
    assert gasolio_entity_id is not None
    assert hass.states.get(gasolio_entity_id).state == "1.689"
    assert phone_entity_id is not None
    assert wifi_entity_id is not None
    wifi_entry = registry.async_get(wifi_entity_id)
    assert wifi_entry is not None
    assert wifi_entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION
    dynamic_entity_ids = {gasolio_entity_id, phone_entity_id, wifi_entity_id}

    coordinator.async_set_updated_data(refreshed_data)
    await hass.async_block_till_done()
    assert {
        entity.entity_id
        for entity in registry.entities.values()
        if entity.config_entry_id == entry.entry_id
    }.issuperset(dynamic_entity_ids)
    disappeared_data = deepcopy(refreshed_data)
    del disappeared_data["fuels"]["Gasolio_self"]
    disappeared_data["station_info"].pop("phoneNumber")
    disappeared_data["services"] = [{"id": 1}]
    coordinator.async_set_updated_data(disappeared_data)
    coordinator.async_set_updated_data(refreshed_data)
    await hass.async_block_till_done()
    assert all(registry.async_get(entity_id) is not None for entity_id in dynamic_entity_ids)

    await hass.services.async_call(DOMAIN, SERVICE_FORCE_CSV_UPDATE, {}, blocking=True)
    await hass.services.async_call(DOMAIN, SERVICE_CLEAR_CACHE, {}, blocking=True)
    location = {"latitude": 41.8759, "longitude": 12.4633, "radius": 1000}
    comparison = await hass.services.async_call(
        DOMAIN,
        SERVICE_COMPARE_STATIONS,
        {"only_open": True, "location": location, "sort_by": "distance", "quantity": "2.5"},
        blocking=True,
        return_response=True,
    )
    assert comparison is not None
    assert hass.states.get(open_entity_id).state == "on"
    assert comparison["ranking"][0]["distance_km"] == 0
    for row in comparison["ranking"]:
        assert row["station_id"] == STATION_ID
        assert row["estimated_total_eur"] == round(row["price"] * 2.5, 2)
    assert comparison["stations"][next(iter(entry.subentries))]["station_id"] == STATION_ID
    json.dumps(comparison)

    with monkeypatch.context() as coordinates:
        station_info = {**coordinator.data["station_info"], "longitude": 181}
        coordinates.setattr(coordinator, "data", {**coordinator.data, "station_info": station_info})
        comparison = await hass.services.async_call(
            DOMAIN,
            SERVICE_COMPARE_STATIONS,
            {"location": location, "sort_by": "distance"},
            blocking=True,
            return_response=True,
        )
    assert comparison["ranking"]
    assert all("distance_km" not in row for row in comparison["ranking"])

    with pytest.raises(ServiceValidationError) as distance_error:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_COMPARE_STATIONS,
            {"sort_by": "distance"},
            blocking=True,
            return_response=True,
        )
    assert distance_error.value.translation_domain == DOMAIN
    assert distance_error.value.translation_key == "distance_sort_requires_origin"

    refresh = await hass.services.async_call(
        DOMAIN,
        SERVICE_REFRESH_PRICES,
        {"station_ids": [STATION_ID]},
        blocking=True,
        return_response=True,
    )
    assert refresh == {
        "refreshed_station_ids": [STATION_ID],
        "refreshed_count": 1,
    }
    registry_search = await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH_REGISTRY,
        {"municipality": "Roma"},
        blocking=True,
        return_response=True,
    )
    assert registry_search is not None
    assert registry_search["result_count"] == 0
    json.dumps(registry_search)

    entity_ids_before_reload = {
        entity.entity_id
        for entity in registry.entities.values()
        if entity.config_entry_id == entry.entry_id
    }
    coordinator_before_reload = next(iter(entry.runtime_data.stations.values())).coordinator
    listener_before_reload = next(iter(entry.runtime_data.stations.values())).listener
    assert listener_before_reload is not None
    csv_manager_before_reload = coordinator_before_reload.csv_manager
    csv_manager_before_reload._stations_cache = {
        station_id: StationRecord(
            id=station_id,
            latitude=41.8759,
            longitude=12.4633,
            municipality=municipality,
            province=province,
        )
        for station_id, municipality, province in (
            (STATION_ID, "Forlì", "FC"),
            ("40001", "Forlì", "RA"),
            ("40002", "Cesena", "FC"),
        )
    }
    nearby = await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH_REGISTRY,
        {"location": location, "municipality": "forli", "province": " fc "},
        blocking=True,
        return_response=True,
    )
    assert [row["station_id"] for row in nearby["results"]] == [STATION_ID]
    assert nearby["results"][0]["distance_km"] == 0
    assert csv_manager_before_reload._cancel_eviction is not None
    for action in (SERVICE_COMPARE_STATIONS, SERVICE_SEARCH_REGISTRY):
        for field in ("latitude", "longitude"):
            with pytest.raises(vol.Invalid, match=field):
                await hass.services.async_call(
                    DOMAIN, action, {field: 0}, blocking=True, return_response=True
                )
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call(
                DOMAIN,
                action,
                {"location": {"latitude": 41.8759}},
                blocking=True,
                return_response=True,
            )
        assert error.value.translation_key == "missing_coordinates"

    fetches_before_reload = fetch_station_data.await_count

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert fetch_station_data.await_count == fetches_before_reload
    assert csv_manager_before_reload._cancel_eviction is None
    assert next(iter(entry.runtime_data.stations.values())).initial_refresh_task is None
    entity_ids_after_reload = {
        entity.entity_id
        for entity in registry.entities.values()
        if entity.config_entry_id == entry.entry_id
    }
    assert entity_ids_after_reload == entity_ids_before_reload
    assert (
        next(iter(entry.runtime_data.stations.values())).coordinator
        is not coordinator_before_reload
    )
    assert next(iter(entry.runtime_data.stations.values())).listener is not None
    assert next(iter(entry.runtime_data.stations.values())).listener is not listener_before_reload

    from types import MappingProxyType

    from homeassistant.config_entries import ConfigSubentry

    count_id = registry.async_get_entity_id("sensor", DOMAIN, f"{HUB_UNIQUE_ID}_monitored_stations")
    assert hass.states.get(count_id).state == "1"
    second = ConfigSubentry(
        data=MappingProxyType({CONF_STATION_ID: "54234"}),
        subentry_type="station",
        title="Second station",
        unique_id="54234",
    )
    hass.config_entries.async_add_subentry(entry, second)
    await hass.async_block_till_done()
    assert len(entry.runtime_data.stations) == 2
    assert hass.states.get(count_id).state == "2"
    assert all(
        station.coordinator.csv_manager is hass.data[DATA_KEY].csv_manager
        for station in entry.runtime_data.stations.values()
    )
    assert hass.data[DATA_KEY].csv_update_listener is not None
    market_id = registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_benzina")
    assert market_id is not None
    assert hass.states.get(market_id).state == "1.798"
    assert registry.async_get(market_id).config_entry_id == entry.entry_id
    descriptions = (await service.async_get_all_descriptions(hass))[DOMAIN]
    for action in (SERVICE_FORCE_CSV_UPDATE, SERVICE_CLEAR_CACHE):
        assert descriptions[action] == {"fields": {}}
    for action in (SERVICE_COMPARE_STATIONS, SERVICE_SEARCH_REGISTRY):
        assert descriptions[action]["fields"]["location"]["selector"] == {
            "location": {"radius": False}
        }
    for action in (SERVICE_COMPARE_STATIONS, SERVICE_REFRESH_PRICES):
        assert descriptions[action]["target"] == {"entity": [{"integration": DOMAIN}]}

    price_entry = registry.async_get(price_entity_id)
    assert price_entry is not None
    first_subentry_id = price_entry.config_subentry_id
    assert first_subentry_id is not None
    floor = floor_registry.async_get(hass).async_create("Station floor")
    area = area_registry.async_get(hass).async_create("Station area", floor_id=floor.floor_id)
    label = label_registry.async_get(hass).async_create("Station label")
    device_registry.async_get(hass).async_update_device(price_entry.device_id, area_id=area.id)
    registry.async_update_entity(price_entity_id, labels={label.label_id})

    comparison = await hass.services.async_call(
        DOMAIN, SERVICE_COMPARE_STATIONS, blocking=True, return_response=True
    )
    assert set(comparison["stations"]) == {first_subentry_id, second.subentry_id}
    for target in (
        {"device_id": price_entry.device_id},
        {"entity_id": price_entity_id},
        {"area_id": area.id},
        {"floor_id": floor.floor_id},
        {"label_id": label.label_id},
    ):
        comparison = await hass.services.async_call(
            DOMAIN, SERVICE_COMPARE_STATIONS, target=target, blocking=True, return_response=True
        )
        assert set(comparison["stations"]) == {first_subentry_id}
        assert comparison["ranking"][0]["subentry_id"] == first_subentry_id
        refresh = await hass.services.async_call(
            DOMAIN, SERVICE_REFRESH_PRICES, target=target, blocking=True, return_response=True
        )
        assert refresh == {"refreshed_station_ids": [STATION_ID], "refreshed_count": 1}

    comparison = await hass.services.async_call(
        DOMAIN,
        SERVICE_COMPARE_STATIONS,
        {"service_mode": "served"},
        blocking=True,
        return_response=True,
    )
    assert comparison["ranking"] == []
    for data in ({"service_mode": "servito"}, {"liters": 10}, {"quantity": -1}):
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN, SERVICE_COMPARE_STATIONS, data, blocking=True, return_response=True
            )

    first_store = Store(hass, 1, f"{DOMAIN}.{first_subentry_id}.data")
    second_store = Store(hass, 1, f"{DOMAIN}.{second.subentry_id}.data")
    assert await first_store.async_load() is not None
    # The HA fixture intercepts writes, so create actual files for the disk sweep.
    first_path, second_path = Path(first_store.path), Path(second_store.path)

    def create_store_files() -> None:
        first_path.parent.mkdir(exist_ok=True)
        first_path.touch()
        second_path.touch()

    await hass.async_add_executor_job(create_store_files)
    issue_id = f"station_not_found_{second.subentry_id}"
    issue_registry.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=True,
        severity=issue_registry.IssueSeverity.ERROR,
        translation_key="station_not_found",
    )
    hub_entity = registry.async_get_or_create(
        "sensor", DOMAIN, "future_hub_entity", config_entry=entry
    )

    with monkeypatch.context() as storage_patch:
        storage_patch.setattr(Store, "async_remove", _REAL_STORE_REMOVE)
        assert hass.config_entries.async_remove_subentry(entry, second.subentry_id)
        await hass.async_block_till_done()
    assert set(entry.runtime_data.stations) == {first_subentry_id}
    assert await first_store.async_load() is not None
    assert await hass.async_add_executor_job(first_path.is_file)
    assert not await hass.async_add_executor_job(second_path.exists)
    assert issue_registry.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert registry.async_get(hub_entity.entity_id) is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.data[DATA_KEY].csv_manager is None
    assert hass.data[DATA_KEY].csv_update_listener is None
    assert hass.services.has_service(DOMAIN, SERVICE_FORCE_CSV_UPDATE)
    assert hass.services.has_service(DOMAIN, SERVICE_CLEAR_CACHE)
    assert hass.services.has_service(DOMAIN, SERVICE_COMPARE_STATIONS)
    assert hass.services.has_service(DOMAIN, SERVICE_REFRESH_PRICES)
    assert hass.services.has_service(DOMAIN, SERVICE_SEARCH_REGISTRY)
    enabled_entity_ids_after_reload = {
        entity_id
        for entity_id in entity_ids_after_reload
        if (entry_obj := registry.async_get(entity_id)) is not None
        and entry_obj.disabled_by is None
    }
    unloaded_states = {
        entity_id: hass.states.get(entity_id).state
        for entity_id in enabled_entity_ids_after_reload
        if hass.states.get(entity_id) is not None
    }
    assert unloaded_states == dict.fromkeys(enabled_entity_ids_after_reload, "unavailable")
    assert fetch_station_data.await_count >= 3


async def test_refresh_button_is_translated_and_targets_its_station(hass, monkeypatch) -> None:
    """Register a native device action and exercise it through HA services."""
    from homeassistant.helpers import device_registry as dr

    fetch = AsyncMock(return_value=_station_payload())
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data", fetch
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Station",
        unique_id=f"station_{STATION_ID}",
        data={CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("button", DOMAIN, f"{STATION_ID}_refresh_prices")
    assert entity_id is not None
    entity = registry.async_get(entity_id)
    device = dr.async_get(hass).async_get(entity.device_id)
    assert (DOMAIN, STATION_ID) in device.identifiers
    assert hass.states.get(entity_id).attributes["friendly_name"].endswith("Refresh prices")
    coordinator = next(iter(entry.runtime_data.stations.values())).coordinator
    refresh = AsyncMock()
    monkeypatch.setattr(coordinator, "async_request_refresh", refresh)
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
    refresh.assert_awaited_once()
    coordinator.last_update_success = False
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state != "unavailable"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unavailable"
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (
        registry.async_get_entity_id("button", DOMAIN, f"{STATION_ID}_refresh_prices") == entity_id
    )
    assert hass.states.get(entity_id).state != "unavailable"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_reload_releases_csv_cache_and_market_summary_references(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Release CSV caches and MarketSummaryState cycles immediately on reload/unload."""
    import weakref

    from homeassistant.config_entries import ConfigSubentryData

    from custom_components.osservaprezzi_carburanti import sensor as sensor_mod
    from custom_components.osservaprezzi_carburanti.const import (
        HUB_UNIQUE_ID,
        SUBENTRY_TYPE_STATION,
    )
    from custom_components.osservaprezzi_carburanti.models import StationRecord

    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=_station_payload()),
    )
    monkeypatch.setattr(CSVStationManager, "async_load_metadata", AsyncMock())
    monkeypatch.setattr(CSVStationManager, "async_initialize", AsyncMock(return_value=True))

    markets: weakref.WeakSet[sensor_mod.MarketSummaryState] = weakref.WeakSet()
    original_init = sensor_mod.MarketSummaryState.__init__

    def track_market(self, *args, **kwargs) -> None:
        original_init(self, *args, **kwargs)
        markets.add(self)

    monkeypatch.setattr(sensor_mod.MarketSummaryState, "__init__", track_market)

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id=HUB_UNIQUE_ID,
        title="Osservaprezzi",
        data={},
        options={"market_summary_enabled": True},
        subentries_data=[
            ConfigSubentryData(
                data={CONF_STATION_ID: STATION_ID},
                subentry_type=SUBENTRY_TYPE_STATION,
                title=STATION_ID,
                unique_id=STATION_ID,
            )
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    first_manager = hass.data[DATA_KEY].csv_manager
    assert first_manager is not None
    record = StationRecord(id=STATION_ID, name="Station", province="RM")
    first_manager._stations_cache = {STATION_ID: record}
    first_manager._pinned_stations = {STATION_ID: record}
    first_manager._snapshot_cache = (record,)
    first_manager._snapshot_source = first_manager._stations_cache
    first_manager._province_index = {"rm": [0]}

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    # The unloaded CSV manager released its registry cache and listeners immediately.
    assert first_manager._stations_cache == {}
    assert first_manager._pinned_stations == {}
    assert first_manager._snapshot_cache is None
    assert first_manager._snapshot_source is None
    assert first_manager._province_index is None
    assert first_manager._listeners == []
    # Only the active MarketSummaryState remains alive without needing manual GC.
    assert len(markets) == 1

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(markets) == 0
