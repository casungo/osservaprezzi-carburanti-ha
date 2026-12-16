"""Home Assistant contracts for the hub and station subentries."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol
from freezegun import freeze_time
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components.config import device_registry as device_registry_commands
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import MATCH_ALL, STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import Context
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_platform, issue_registry
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.osservaprezzi_carburanti import (
    async_migrate_entry,
    config_flow,
    diagnostics,
)
from custom_components.osservaprezzi_carburanti.const import (
    CONF_CRON_EXPRESSION,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    CSV_REGISTRY_STALE_ISSUE,
    CSV_UPDATE_INTERVAL,
    CSV_URL,
    DEFAULT_CRON_EXPRESSION,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    HUB_UNIQUE_ID,
    SERVICE_CLEAR_CACHE,
    SERVICE_COMPARE_STATIONS,
    SERVICE_FORCE_CSV_UPDATE,
    SERVICE_REFRESH_PRICES,
)
from custom_components.osservaprezzi_carburanti.csv_manager import (
    CACHE_VERSION,
    CSVStationManager,
    get_shared_csv_manager,
)
from tests.ha.test_init import _station_payload


def station(station_id: str) -> dict:
    return {
        "data": {CONF_STATION_ID: station_id},
        "subentry_type": "station",
        "title": f"Station {station_id}",
        "unique_id": station_id,
    }


def hub(*stations: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id=HUB_UNIQUE_ID,
        data={},
        subentries_data=[station(value) for value in stations],
    )


async def test_unloaded_hub_diagnostics_includes_configured_stations(hass):
    entry = hub("123", "456")
    entry.add_to_hass(hass)

    result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)

    assert result["loaded"] is False
    assert result["station_count"] == len(result["stations"]) == 2
    assert result["stations"] == {
        subentry_id: {"data": {CONF_STATION_ID: "**REDACTED**"}, "coordinator": None}
        for subentry_id in entry.subentries
    }


@pytest.mark.parametrize("service", [SERVICE_CLEAR_CACHE, SERVICE_FORCE_CSV_UPDATE])
async def test_maintenance_service_permissions(
    hass, monkeypatch, hass_read_only_user, hass_admin_user, service
):
    assert await async_setup_component(hass, DOMAIN, {})
    manager = get_shared_csv_manager(hass)
    clear_cache = AsyncMock(return_value=True)
    initialize = AsyncMock(return_value=True)
    update_csv = AsyncMock(return_value=True)
    monkeypatch.setattr(manager, "async_clear_cache", clear_cache)
    monkeypatch.setattr(manager, "async_initialize", initialize)
    monkeypatch.setattr(manager, "async_update_csv_data", update_csv)

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN, service, blocking=True, context=Context(user_id=hass_read_only_user.id)
        )
    clear_cache.assert_not_awaited()
    initialize.assert_not_awaited()
    update_csv.assert_not_awaited()

    for context in (Context(user_id=hass_admin_user.id), Context()):
        await hass.services.async_call(DOMAIN, service, blocking=True, context=context)

    if service == SERVICE_CLEAR_CACHE:
        assert clear_cache.await_count == initialize.await_count == 2
        update_csv.assert_not_awaited()
    else:
        assert update_csv.await_count == 2
        update_csv.assert_awaited_with(force_update=True)
        clear_cache.assert_not_awaited()
        initialize.assert_not_awaited()


@pytest.mark.parametrize(
    ("version", "data", "options", "fuel_suffix", "cron", "retired"),
    [
        pytest.param(
            1,
            {"station_id": "123"},
            {"update_time": "07:15:00"},
            "self",
            "15 7 * * *",
            [],
            id="v1.1.x",
        ),
        pytest.param(
            1,
            {"station_id": " 123 ", "config_type": "station"},
            {"cron_expression": "0 6 * * *"},
            "self",
            "0 6 * * *",
            [("sensor", "open_closed"), ("sensor", "service_1")],
            id="v2.0.0-station",
        ),
        pytest.param(
            2,
            {"station_id": 123, "config_type": "station"},
            {},
            "servito",
            None,
            [
                ("sensor", "open_closed"),
                ("sensor", "service_1"),
                ("geo_location", "geo"),
                ("sensor", "brand"),
            ],
            id="v2.1.5",
        ),
    ],
)
async def test_historical_station_setup(
    hass, monkeypatch, version, data, options, fuel_suffix, cron, retired
):
    payload = _station_payload("123")
    payload["fuels"][0]["isSelf"] = fuel_suffix == "self"
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=payload),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = MockConfigEntry(domain=DOMAIN, version=version, data=data, options=options)
    entry.add_to_hass(hass)
    registry, devices = er.async_get(hass), dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "123")}
    )
    preserved = {}
    for suffix in (f"Benzina_{fuel_suffix}", "location"):
        entity = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"123_{suffix}",
            config_entry=entry,
            device_id=device.id,
            suggested_object_id=f"my_{suffix}",
        )
        registry.async_update_entity(entity.entity_id, name=f"My {suffix}")
        preserved[suffix] = entity.entity_id
    removed = [
        registry.async_get_or_create(
            domain,
            DOMAIN,
            f"123_{suffix}",
            config_entry=entry,
            device_id=device.id,
        ).entity_id
        for domain, suffix in retired
    ]

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 3
    assert entry.unique_id == HUB_UNIQUE_ID
    subentry = next(iter(entry.subentries.values()))
    assert subentry.unique_id == subentry.data[CONF_STATION_ID] == "123"
    assert subentry.data.get(CONF_CRON_EXPRESSION) == cron
    assert "update_time" not in (entry.data.keys() | entry.options.keys() | subentry.data.keys())
    for suffix, entity_id in preserved.items():
        entity = registry.async_get(entity_id)
        assert entity is not None
        assert entity.name == f"My {suffix}"
        assert entity.device_id == device.id
        assert entity.config_subentry_id == subentry.subentry_id
    assert all(registry.async_get(entity_id) is None for entity_id in removed)
    open_entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, "123_open_closed")
    assert open_entity_id is not None
    assert hass.states.get(open_entity_id) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_migration_rejects_v2_zone_entry(hass):
    data = {"config_type": "zone", "latitude": 41.9, "longitude": 12.5}
    entry = MockConfigEntry(domain=DOMAIN, version=1, data=data)
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is False
    assert entry.version == 1
    assert entry.data == data


async def test_migration_consolidates_registries(hass, hass_storage, monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(side_effect=lambda hass, station_id: _station_payload(station_id)),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entries = [
        MockConfigEntry(
            domain=DOMAIN,
            version=2,
            unique_id=f"station_{value}",
            data={CONF_STATION_ID: value, CONF_TRACKED_SERVICE_MODES: ["servito", "self"]},
            options={
                CONF_TRACKED_SERVICE_MODES: ["servito"],
                CONF_CRON_EXPRESSION: "15 7 * * *",
                CONF_PRICE_STALE_HOURS: 48,
                CONF_TRACKED_FUELS: ["Benzina"],
            }
            if value == "123"
            else {
                CONF_CRON_EXPRESSION: DEFAULT_CRON_EXPRESSION,
                CONF_PRICE_STALE_HOURS: DEFAULT_PRICE_STALE_HOURS,
                CONF_TRACKED_FUELS: [],
                CONF_TRACKED_SERVICE_MODES: [],
            },
            title=f"Station {value}",
        )
        for value in ("123", "456")
    ]
    registry, devices = er.async_get(hass), dr.async_get(hass)
    original = []
    for entry, value in zip(entries, ("123", "456"), strict=True):
        entry.add_to_hass(hass)
        device = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, value)}
        )
        fuel_suffix = "servito" if value == "123" else "self"
        entity = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{value}_Benzina_{fuel_suffix}",
            config_entry=entry,
            device_id=device.id,
        )
        registry.async_update_entity(entity.entity_id, name=f"My fuel {value}")
        original.append((device.id, entity.entity_id))
    old_hub_store = Store(hass, 1, f"{DOMAIN}.{entries[0].entry_id}.data")
    now = dt_util.utcnow()
    history = [
        {"date": (now - timedelta(days=days)).date().isoformat(), "price": 1.798}
        for days in range(29, -1, -1)
    ]
    cached_payload = {
        "station_info": {"id": 123},
        "fuels": {
            "Benzina_servito": {
                "price": 1.798,
                "last_update": now.isoformat(),
                "price_history": history,
            }
        },
        "last_update": now.isoformat(),
        "opening_hours": [],
        "services": [],
    }
    await old_hub_store.async_save(cached_payload)
    assert old_hub_store.key in hass_storage
    assert await async_migrate_entry(hass, entries[0])
    assert old_hub_store.key not in hass_storage
    first_station = next(iter(entries[0].subentries.values()))
    station_store = Store(hass, 1, f"{DOMAIN}.{first_station.subentry_id}.data")
    assert await station_store.async_load() == cached_payload
    assert registry.async_get(original[0][1]) is not None
    legacy_market = devices.async_get_or_create(
        config_entry_id=entries[1].entry_id, identifiers={(DOMAIN, "market_summary")}
    )
    legacy_summary = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "market_cheapest_benzina",
        config_entry=entries[1],
        device_id=legacy_market.id,
    )
    assert await async_migrate_entry(hass, entries[1])
    assert registry.async_get(original[1][1]) is not None
    await hass.async_block_till_done()
    assert hass.config_entries.async_get_entry(entries[1].entry_id) is None
    assert entries[0].unique_id == HUB_UNIQUE_ID
    assert devices.async_get(legacy_market.id) is None
    migrated_summary = registry.async_get(legacy_summary.entity_id)
    assert migrated_summary.config_entry_id == entries[0].entry_id
    hub_device = devices.async_get_device_by_identifier(
        (DOMAIN, HUB_UNIQUE_ID), entries[0].entry_id
    )
    assert hub_device is not None
    assert migrated_summary.device_id == hub_device.id
    assert len(entries[0].subentries) == 2
    assert first_station.data == {
        CONF_STATION_ID: "123",
        CONF_CRON_EXPRESSION: "15 7 * * *",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_FUELS: ["Benzina"],
        CONF_TRACKED_SERVICE_MODES: ["served"],
    }
    second_station = next(s for s in entries[0].subentries.values() if s.unique_id == "456")
    assert second_station.data == {CONF_STATION_ID: "456"}
    for subentry, (device_id, _) in zip((first_station, second_station), original, strict=True):
        migrated_device = devices.async_get(device_id)
        assert migrated_device is not None
        assert migrated_device.config_entry_id == entries[0].entry_id
        assert migrated_device.config_subentry_id == subentry.subentry_id
    assert await hass.config_entries.async_setup(entries[0].entry_id)
    await hass.async_block_till_done()
    coordinator = entries[0].runtime_data.stations[first_station.subentry_id].coordinator
    assert coordinator.data["fuels"]["Benzina_servito"]["price_history"] == history
    for value, (device_id, entity_id) in zip(("123", "456"), original, strict=True):
        subentry = next(s for s in entries[0].subentries.values() if s.unique_id == value)
        entity = registry.async_get(entity_id)
        assert entity.config_entry_id == entries[0].entry_id
        assert entity.config_subentry_id == subentry.subentry_id
        assert entity.device_id == device_id
        assert entity.name == f"My fuel {value}"
        assert devices.async_get(device_id) is not None
    assert await hass.config_entries.async_unload(entries[0].entry_id)


async def test_subentry_add_and_reconfigure(hass, monkeypatch):
    entry = hub("123")
    entry.add_to_hass(hass)
    monkeypatch.setattr(
        config_flow, "_validate_station", AsyncMock(return_value={"name": "Station"})
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(side_effect=lambda hass, station_id: _station_payload(station_id)),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "station"), context={"source": "user"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "station_id"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: "456"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    subentry = next(s for s in entry.subentries.values() if s.unique_id == "456")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.update_listeners
    previous_runtime = entry.runtime_data
    context = {"source": "reconfigure", "subentry_id": subentry.subentry_id}
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "station"),
        context=context.copy(),
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "station_settings"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "refresh_schedule": "every_six_hours",
            "price_stale_hours": "48",
            "tracked_fuels": ["Benzina"],
            "tracked_service_modes": ["self"],
        },
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not previous_runtime
    coordinator = entry.runtime_data.stations[subentry.subentry_id].coordinator
    assert coordinator.subentry.data[CONF_PRICE_STALE_HOURS] == 48
    assert coordinator.subentry.data[CONF_CRON_EXPRESSION] == "0 */6 * * *"

    assert entry.update_listeners
    previous_runtime = entry.runtime_data
    issue_id = f"station_not_found_{subentry.subentry_id}"
    issue_registry.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=issue_registry.IssueSeverity.ERROR,
        translation_key="station_not_found",
    )
    repairs = issue_registry.async_get(hass)
    assert repairs.async_get_issue(DOMAIN, issue_id) is not None
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "station"), context=context.copy()
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "change_station"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "station_id"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: "789"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert repairs.async_get_issue(DOMAIN, issue_id) is None
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not previous_runtime
    replacement = entry.runtime_data.stations[subentry.subentry_id]
    assert replacement.station_id == "789"
    assert replacement.coordinator.subentry.data[CONF_PRICE_STALE_HOURS] == 48


async def test_beta_1_hub_upgrades_to_beta_2(hass, monkeypatch):
    def stale_payload(hass, station_id):
        payload = _station_payload(station_id)
        payload["fuels"][0]["insertDate"] = (dt_util.utcnow() - timedelta(days=7)).isoformat()
        return payload

    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(side_effect=stale_payload),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id=HUB_UNIQUE_ID,
        options={},
        subentries_data=[station("123")],
    )
    entry.add_to_hass(hass)
    subentry = next(iter(entry.subentries.values()))
    registry, devices = er.async_get(hass), dr.async_get(hass)
    stale_station = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "456")}
    )
    legacy_market = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "market_summary")}
    )
    market = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "market_cheapest_benzina",
        config_entry=entry,
        device_id=legacy_market.id,
        suggested_object_id="my_cheapest_benzina",
    )
    registry.async_update_entity(market.entity_id, name="My cheapest Benzina")
    station_device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        config_subentry_id=subentry.subentry_id,
        identifiers={(DOMAIN, "123")},
    )
    fuel = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "123_Benzina_self",
        config_entry=entry,
        config_subentry_id=subentry.subentry_id,
        device_id=station_device.id,
        suggested_object_id="my_station_benzina",
    )
    registry.async_update_entity(fuel.entity_id, name="My station Benzina")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert devices.async_get(legacy_market.id) is None
    assert devices.async_get(stale_station.id) is None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    hub_device = devices.async_get_device_by_identifier((DOMAIN, HUB_UNIQUE_ID), entry.entry_id)
    assert hub_device is not None
    assert registry.async_get_entity_id("sensor", DOMAIN, market.unique_id) == market.entity_id
    migrated_market = registry.async_get(market.entity_id)
    assert migrated_market.device_id == hub_device.id
    assert migrated_market.name == "My cheapest Benzina"
    assert registry.async_get_entity_id("sensor", DOMAIN, fuel.unique_id) == fuel.entity_id
    assert registry.async_get(fuel.entity_id).name == "My station Benzina"
    assert hass.states.get(market.entity_id).state == "1.798"
    assert hass.states.get(fuel.entity_id) is not None
    assert entry.options == {}
    market_options = (await diagnostics.async_get_config_entry_diagnostics(hass, entry))[
        "market_summary"
    ]
    assert market_options["enabled"] is True
    assert market_options["exclude_stale"] is False

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("selected", [[], ["Benzina", " HVO "]])
async def test_market_summary_boot_with_saved_custom_values(hass, monkeypatch, selected):
    payload = _station_payload("123")
    payload["fuels"][0]["insertDate"] = dt_util.utcnow().isoformat()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=payload),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id=HUB_UNIQUE_ID,
        data={},
        options={
            "tracked_fuels": [" Benzina ", " HVO ", "   "],
            "market_summary_fuels": [*selected, "---", "   "],
        },
        subentries_data=[station("123")],
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    average = registry.async_get_or_create(
        "sensor", DOMAIN, "market_average_benzina", config_entry=entry
    )
    registry.async_update_entity(average.entity_id, name="My average")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(average.entity_id).name == "My average"
    assert float(hass.states.get(average.entity_id).state) == payload["fuels"][0]["price"]
    station_sensor = registry.async_get_entity_id("sensor", DOMAIN, "123_Benzina_self")
    assert station_sensor
    assert float(hass.states.get(station_sensor).state) == payload["fuels"][0]["price"]
    for kind in ("average", "cheapest"):
        assert registry.async_get_entity_id("sensor", DOMAIN, f"market_{kind}_") is None
        hvo = registry.async_get_entity_id("sensor", DOMAIN, f"market_{kind}_hvo")
        if selected:
            assert hvo
            assert hass.states.get(hvo).state == STATE_UNAVAILABLE
        else:
            assert hvo is None

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("selected", [[], ["GPL"]], ids=["auto", "explicit"])
@pytest.mark.parametrize(
    ("is_self", "price", "stale"),
    [
        pytest.param(False, 0.8, False, id="served-only"),
        pytest.param(True, 0, False, id="zero-price"),
        pytest.param(True, None, False, id="missing-price"),
        pytest.param(True, 0.8, True, id="stale-price"),
    ],
)
async def test_market_summary_discovery_eligibility(
    hass, monkeypatch, selected, is_self, price, stale
):
    payload = _station_payload("123")
    updated = dt_util.utcnow() - timedelta(days=8 if stale else 0)
    payload["fuels"][0].update(
        name="GPL", price=price, isSelf=is_self, insertDate=updated.isoformat()
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=payload),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id=HUB_UNIQUE_ID,
        options={
            "market_summary_fuels": selected,
            "market_summary_service_mode": "self",
            "market_summary_exclude_stale": True,
        },
        subentries_data=[station("123")],
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    registry = er.async_get(hass)
    for kind in ("cheapest", "average"):
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"market_{kind}_gpl")
        if selected or stale:
            assert entity_id
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        else:
            assert entity_id is None

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_market_summary_tracks_station_updates(hass, monkeypatch):
    def fresh_payload(hass, station_id):
        payload = _station_payload(station_id)
        payload["fuels"][0]["insertDate"] = dt_util.utcnow().isoformat()
        return payload

    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(side_effect=fresh_payload),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = hub("123", "456")
    entry.add_to_hass(hass)
    registry, devices = er.async_get(hass), dr.async_get(hass)
    legacy_market = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "market_summary")}
    )
    legacy_average = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "market_average_benzina",
        config_entry=entry,
        device_id=legacy_market.id,
    )
    registry.async_update_entity(legacy_average.entity_id, name="My average")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hub_device = devices.async_get_device_by_identifier((DOMAIN, HUB_UNIQUE_ID), entry.entry_id)
    assert hub_device is not None
    assert entry.runtime_data.hub_device_id == hub_device.id
    assert hub_device.name == "Osservaprezzi Carburanti"
    assert hub_device.manufacturer == "MIMIT"
    assert hub_device.model == "Osservaprezzi Carburanti"
    assert hub_device.configuration_url == "https://carburanti.mise.gov.it/"
    assert hub_device.entry_type is dr.DeviceEntryType.SERVICE
    assert devices.async_get(legacy_market.id) is None
    config_diagnostics = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    hub_diagnostics = await diagnostics.async_get_device_diagnostics(hass, entry, hub_device)
    assert hub_diagnostics == {
        key: value for key, value in config_diagnostics.items() if key != "stations"
    }
    assert hub_diagnostics["station_count"] == 2
    assert hub_diagnostics["market_summary"]["valid_station_counts"]["benzina"] == 2
    for station_id in ("123", "456"):
        station_device = devices.async_get_device_by_identifier(
            (DOMAIN, station_id), entry.entry_id
        )
        assert station_device.via_device_id == hub_device.id
        assert station_device.entry_type is dr.DeviceEntryType.SERVICE
        subentry = next(item for item in entry.subentries.values() if item.unique_id == station_id)
        station_diagnostics = await diagnostics.async_get_device_diagnostics(
            hass, entry, station_device
        )
        assert station_diagnostics == {
            "integration_version": config_diagnostics["integration_version"],
            "ha_version": config_diagnostics["ha_version"],
            "python_version": config_diagnostics["python_version"],
            "loaded": True,
            "station": config_diagnostics["stations"][subentry.subentry_id],
            "registry": hub_diagnostics["registry"],
        }
        assert station_diagnostics["station"]["data"][CONF_STATION_ID] == "**REDACTED**"
    cheapest = registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_benzina")
    average = registry.async_get_entity_id("sensor", DOMAIN, "market_average_benzina")
    assert cheapest
    assert average == legacy_average.entity_id
    entities = {
        entity_id: entity
        for platform in entity_platform.async_get_platforms(hass, DOMAIN)
        if platform.config_entry is entry
        for entity_id, entity in platform.entities.items()
    }
    assert {cheapest, average} <= entities.keys()
    for entity_id, entity in entities.items():
        assert entity.should_poll is False, entity_id
    assert registry.async_get(average).name == "My average"
    assert registry.async_get(average).device_id == hub_device.id
    assert registry.async_get(cheapest).device_id == hub_device.id
    assert registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_gpl") is None
    first, second = entry.runtime_data.stations.values()
    data = dict(second.coordinator.data)
    data["fuels"] = {"Benzina_self": {"price": 1.2}, "GPL_servito": {"price": 0.8}}
    second.coordinator.async_set_updated_data(data)
    await hass.async_block_till_done()
    for entity_id, expected_price in ((cheapest, 1.2), (average, 1.499)):
        entity = entities[entity_id]
        assert MATCH_ALL in entity._unrecorded_attributes
        state = hass.states.get(entity_id)
        assert float(state.state) == expected_price
        assert state.attributes["state_class"] == "measurement"
        assert entity.extra_state_attributes
        for name, value in entity.extra_state_attributes.items():
            assert state.attributes[name] == value
    assert registry.async_get(cheapest).config_subentry_id is None
    assert first.coordinator is not second.coordinator
    count_id = registry.async_get_entity_id("sensor", DOMAIN, f"{HUB_UNIQUE_ID}_monitored_stations")
    assert hass.states.get(count_id).state == "2"
    refresh_id = registry.async_get_entity_id(
        "button", DOMAIN, f"{HUB_UNIQUE_ID}_refresh_all_prices"
    )
    refreshes = [AsyncMock(), AsyncMock()]
    for station_runtime, refresh in zip((first, second), refreshes, strict=True):
        monkeypatch.setattr(station_runtime.coordinator, "async_request_manual_refresh", refresh)
    await hass.services.async_call("button", "press", {"entity_id": refresh_id}, blocking=True)
    for refresh in refreshes:
        refresh.assert_awaited_once()
    first_device = devices.async_get_device_by_identifier((DOMAIN, "123"), entry.entry_id)
    first_sensor = registry.async_get_entity_id("sensor", DOMAIN, "123_Benzina_self")
    assert first_sensor is not None
    for target in (
        {"device_id": hub_device.id, "exclude": {"device_id": first_device.id}},
        {"entity_id": count_id, "exclude": {"entity_id": first_sensor}},
        {"entity_id": "all", "exclude": {"entity_id": first_sensor}},
        {"exclude": {"device_id": first_device.id}},
        {"device_id": [first_device.id, station_device.id], "exclude": {"entity_id": first_sensor}},
    ):
        comparison = await hass.services.async_call(
            DOMAIN, SERVICE_COMPARE_STATIONS, target=target, blocking=True, return_response=True
        )
        assert set(comparison["stations"]) == {
            subentry.subentry_id
            for subentry in entry.subentries.values()
            if subentry.unique_id == "456"
        }
        for refresh in refreshes:
            refresh.reset_mock()
        refreshed = await hass.services.async_call(
            DOMAIN, SERVICE_REFRESH_PRICES, target=target, blocking=True, return_response=True
        )
        assert refreshed["refreshed_station_ids"] == ["456"]
        refreshes[0].assert_not_awaited()
        refreshes[1].assert_awaited_once()
    comparison = await hass.services.async_call(
        DOMAIN,
        SERVICE_COMPARE_STATIONS,
        target={"entity_id": "none"},
        blocking=True,
        return_response=True,
    )
    assert comparison["stations"] == {}
    for target in (
        {"device_id": hub_device.id},
        {"entity_id": count_id},
        {"entity_id": cheapest},
    ):
        comparison = await hass.services.async_call(
            DOMAIN, SERVICE_COMPARE_STATIONS, target=target, blocking=True, return_response=True
        )
        assert set(comparison["stations"]) == set(entry.subentries)
        for refresh in refreshes:
            refresh.reset_mock()
        refreshed = await hass.services.async_call(
            DOMAIN, SERVICE_REFRESH_PRICES, target=target, blocking=True, return_response=True
        )
        assert set(refreshed["refreshed_station_ids"]) == {"123", "456"}
        for refresh in refreshes:
            refresh.assert_awaited_once()
    first.coordinator.last_refresh_from_cache = True
    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call("button", "press", {"entity_id": refresh_id}, blocking=True)
    assert raised.value.translation_key == "station_refresh_failed"
    assert raised.value.translation_placeholders == {"count": "1"}
    assert all(refresh.await_count == 2 for refresh in refreshes)
    gpl = registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_gpl")
    assert gpl
    assert float(hass.states.get(gpl).state) == 0.8
    second.coordinator.async_set_updated_data({**data, "fuels": {}})
    await hass.async_block_till_done()
    assert hass.states.get(gpl).state == STATE_UNAVAILABLE
    station_gpl = registry.async_get_entity_id("sensor", DOMAIN, "456_GPL_servito")
    assert station_gpl
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get_entity_id("sensor", DOMAIN, "456_GPL_servito") == station_gpl
    assert registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_gpl") == gpl
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_hub_options_apply_on_reload_with_station_overrides(hass, monkeypatch):
    def served_payload(hass, station_id):
        payload = _station_payload(station_id)
        payload["fuels"][0]["insertDate"] = (dt_util.utcnow() - timedelta(hours=12)).isoformat()
        payload["fuels"].append({**payload["fuels"][0], "isSelf": False, "price": 1.9})
        payload["fuels"].append({**payload["fuels"][-1], "name": "GPL", "fuelId": 4, "price": 0.8})
        extra_fuel = "HVO" if station_id == "123" else "Blue Diesel"
        payload["fuels"].append(
            {**payload["fuels"][-1], "name": extra_fuel, "fuelId": 99, "price": 1.7}
        )
        for name, fuel_id, price, is_self in (
            ("GNL", 98, 1.3, False),
            ("Gasolio", 2, 1.6, True),
            ("Metano", 5, 1.4, True),
        ):
            payload["fuels"].append(
                {
                    **payload["fuels"][0],
                    "name": name,
                    "fuelId": fuel_id,
                    "price": price,
                    "isSelf": is_self,
                }
            )
        return payload

    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(side_effect=served_payload),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    override = station("456")
    override["data"].update(
        {
            "cron_expression": "0 7 * * *",
            "price_stale_hours": 6,
            "tracked_service_modes": [],
            "tracked_fuels": [],
        }
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="hub",
        data={},
        subentries_data=[station("123"), override],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)

    def entity_id(unique_id):
        return registry.async_get_entity_id("sensor", DOMAIN, unique_id)

    def state(unique_id):
        return hass.states.get(entity_id(unique_id))

    station_sensors = ("123_location", "123_next_change", "123_company")
    hub_sensors = ("hub_csv_registry_last_update", "hub_monitored_stations")
    preserved_ids = {
        unique_id: entity_id(unique_id) for unique_id in (*station_sensors, *hub_sensors)
    }
    assert all(preserved_ids.values())
    market_pairs = ("cheapest", "average")
    standard_ids = {
        (kind, fuel): entity_id(f"market_{kind}_{fuel}")
        for kind in market_pairs
        for fuel in ("benzina", "gasolio", "gpl", "metano")
    }
    assert standard_ids == {
        (kind, fuel): f"sensor.osservaprezzi_carburanti_{kind}_{fuel}"
        for kind in market_pairs
        for fuel in ("benzina", "gasolio", "gpl", "metano")
    }
    assert not any(
        entity_id(f"market_{kind}_{fuel}")
        for kind in market_pairs
        for fuel in ("hvo", "gnl", "blue_diesel")
    )
    removed_by_selection = [f"market_{kind}_gpl" for kind in market_pairs]
    assert all(entity_id(unique_id) for unique_id in removed_by_selection)
    assert entity_id("123_Benzina_self")
    assert entity_id("123_GPL_servito")
    previous_runtime = entry.runtime_data
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["next_run"] != "—"
    fields = result["data_schema"].schema
    fields = {**fields, **fields["market_summary"].schema.schema}
    optional_fields = {key.schema for key in fields if isinstance(key, vol.Optional)}
    assert {"tracked_fuels", "tracked_service_modes", "market_summary_fuels"} <= optional_fields
    selectors = {key.schema: selector for key, selector in fields.items()}
    assert selectors["refresh_schedule"].config["options"] == [
        "daily",
        "twice_daily",
        "every_six_hours",
        "weekdays",
        "mimit_smart",
        "custom",
    ]
    assert set(selectors["tracked_fuels"].config["options"]) == {
        "Benzina",
        "Gasolio",
        "GPL",
        "Metano",
        "HVO",
        "Blue Diesel",
        "GNL",
    }
    assert selectors["market_summary_fuels"].config == selectors["tracked_fuels"].config
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh_schedule": "every_six_hours",
            "price_stale_hours": "48",
            "tracked_service_modes": ["served"],
            "tracked_fuels": [" Benzina ", "benzina", "   "],
            "market_summary": {
                "market_summary_fuels": ["Benzina", "Metano", " HVO ", "hvo!", "GNL", "---", "   "],
                "market_summary_service_mode": "served",
                "market_summary_exclude_stale": True,
            },
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data is not previous_runtime
    assert entry.options["tracked_fuels"] == ["Benzina"]
    assert entry.options["market_summary_fuels"] == ["Benzina", "Metano", "HVO", "GNL"]
    inherited, overridden = entry.runtime_data.stations.values()
    assert {**entry.options, **inherited.coordinator.subentry.data}[
        "cron_expression"
    ] == "0 */6 * * *"
    assert {**entry.options, **overridden.coordinator.subentry.data}[
        "cron_expression"
    ] == "0 7 * * *"
    assert entity_id("123_Benzina_self") is None
    assert entity_id("123_GPL_servito") is None
    assert entity_id("456_GPL_servito")
    assert all(entity_id(unique_id) is None for unique_id in removed_by_selection)
    assert {unique_id: entity_id(unique_id) for unique_id in preserved_ids} == preserved_ids
    assert state("123_Benzina_servito").attributes["price_is_stale"] is False
    assert state("456_Benzina_self").attributes["price_is_stale"] is True
    assert state("market_cheapest_metano").state == STATE_UNAVAILABLE
    assert float(state("market_average_benzina").state) == 1.9
    assert state("market_average_benzina").attributes["stations_compared"] == 1

    for kind in market_pairs:
        for fuel in ("benzina", "metano"):
            assert entity_id(f"market_{kind}_{fuel}") == standard_ids[kind, fuel]
        for slug, label, unit, value in (("hvo", "HVO", "€/L", 1.7), ("gnl", "GNL", "€/kg", 1.3)):
            fuel_state = state(f"market_{kind}_{slug}")
            assert float(fuel_state.state) == value
            assert fuel_state.attributes["unit_of_measurement"] == unit
            assert fuel_state.attributes["friendly_name"].endswith(f"{kind.title()} {label}")

    updated = dict(inherited.coordinator.data)
    updated["fuels"] = {
        key: {**info, "price": 1.5} if key.startswith("HVO_") else info
        for key, info in updated["fuels"].items()
    }
    inherited.coordinator.async_set_updated_data(updated)
    await hass.async_block_till_done()
    assert all(float(state(f"market_{kind}_hvo").state) == 1.5 for kind in market_pairs)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh_schedule": "custom",
            "market_summary": {
                "market_summary_fuels": ["Benzina", "Metano", "GNL"],
                "market_summary_exclude_stale": False,
            },
        },
    )
    assert result["step_id"] == "custom_cron"
    assert result["description_placeholders"]["next_runs"] != "—"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"cron_expression": "invalid"}
    )
    assert result["errors"] == {"cron_expression": "invalid_cron_expression"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"cron_expression": "0 */6 * * *"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert state("market_average_benzina").attributes["stations_compared"] == 2
    assert all(entity_id(f"market_{kind}_hvo") is None for kind in market_pairs)
    assert all(state(f"market_{kind}_gnl") is not None for kind in market_pairs)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "market_summary": {"market_summary_enabled": False},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert all(
        entity_id(f"market_{kind}_{fuel}") is None
        for kind in market_pairs
        for fuel in ("benzina", "metano", "gpl")
    )
    assert {unique_id: entity_id(unique_id) for unique_id in preserved_ids} == preserved_ids
    assert state("123_Benzina_servito") is not None

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "tracked_fuels": [],
            "tracked_service_modes": [],
            "market_summary": {
                "market_summary_enabled": True,
                "market_summary_fuels": ["Benzina", "GPL"],
            },
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert state("123_Benzina_self") is not None
    assert state("123_GPL_servito") is not None
    assert all(state(unique_id) is not None for unique_id in removed_by_selection)
    assert all(state(f"market_{kind}_benzina") is not None for kind in market_pairs)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_empty_hub_registers_diagnostics_and_actions(hass, monkeypatch, aioclient_mock):
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    entry = hub()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    devices = dr.async_get(hass)
    hub_device = devices.async_get_device_by_identifier((DOMAIN, HUB_UNIQUE_ID), entry.entry_id)
    assert hub_device is not None
    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    expected = {
        "csv_registry_last_update": (
            "sensor",
            EntityCategory.DIAGNOSTIC,
            "Station registry last update",
        ),
        "monitored_stations": ("sensor", EntityCategory.DIAGNOSTIC, "Monitored stations"),
        "csv_registry_stale": (
            "binary_sensor",
            EntityCategory.DIAGNOSTIC,
            "Station registry stale",
        ),
        "refresh_all_prices": ("button", EntityCategory.CONFIG, "Refresh all prices"),
        "update_station_registry": ("button", EntityCategory.CONFIG, "Update station registry"),
    }
    disabled = {
        "registry_station_count": "Stations in the registry",
        "stale_prices_count": "Stale prices",
        "last_refresh": "Last live price refresh",
    }
    assert len(entities) == len(expected) + len(disabled)
    for key, name in disabled.items():
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{HUB_UNIQUE_ID}_{key}")
        entity = registry.async_get(entity_id)
        assert entity.device_id == hub_device.id
        assert entity.config_subentry_id is None
        assert entity.entity_category is EntityCategory.DIAGNOSTIC
        assert entity.original_name == name
        assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entity_id) is None
    ids = {}
    for key, (platform, category, name) in expected.items():
        entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{HUB_UNIQUE_ID}_{key}")
        assert entity_id is not None
        entity = registry.async_get(entity_id)
        assert entity.device_id == hub_device.id
        assert entity.config_subentry_id is None
        assert entity.entity_category == category
        assert hass.states.get(entity_id).attributes["friendly_name"].endswith(name)
        ids[key] = entity_id

    timestamp_id = ids["csv_registry_last_update"]
    assert hass.states.get(timestamp_id).state == STATE_UNKNOWN
    count = hass.states.get(ids["monitored_stations"])
    assert count.state == "0"
    assert "state_class" not in count.attributes
    await hass.services.async_call(
        "button", "press", {"entity_id": ids["refresh_all_prices"]}, blocking=True
    )

    manager = get_shared_csv_manager(hass)
    assert len(manager._listeners) == 2
    assert hass.states.get(ids["csv_registry_stale"]).state == "on"
    csv_path = Path(__file__).parents[1] / "unit" / "fixtures" / "mimit_anagrafica_sample.csv"
    aioclient_mock.get(CSV_URL, text=csv_path.read_text())

    async def press_csv_update():
        await hass.services.async_call(
            "button", "press", {"entity_id": ids["update_station_registry"]}, blocking=True
        )

    def timestamp_state():
        return hass.states.get(timestamp_id).state

    now = dt_util.now().replace(microsecond=0)
    monkeypatch.setattr(dt_util, "now", lambda: now)

    def create_stale_issue():
        issue_registry.async_create_issue(
            hass,
            DOMAIN,
            CSV_REGISTRY_STALE_ISSUE,
            is_fixable=False,
            severity=issue_registry.IssueSeverity.WARNING,
            translation_key=CSV_REGISTRY_STALE_ISSUE,
        )

    repairs = issue_registry.async_get(hass)
    create_stale_issue()
    await press_csv_update()
    assert repairs.async_get_issue(DOMAIN, CSV_REGISTRY_STALE_ISSUE) is None
    assert manager.get_station_by_id("999999999") is None
    await manager.async_evict_full_registry()
    assert manager.is_data_available("999999999")
    first_timestamp = timestamp_state()
    assert dt_util.parse_datetime(first_timestamp) == manager.last_update
    assert dt_util.parse_datetime(first_timestamp).utcoffset() == timedelta(0)
    assert hass.states.get(timestamp_id).attributes["device_class"] == "timestamp"

    aioclient_mock.clear_requests()
    aioclient_mock.get(CSV_URL, status=304)
    now += timedelta(seconds=1)
    await press_csv_update()
    assert timestamp_state() != first_timestamp
    assert dt_util.parse_datetime(timestamp_state()) == manager.last_update
    assert manager.is_data_available("999999999")

    aioclient_mock.clear_requests()
    aioclient_mock.get(CSV_URL, status=503)
    create_stale_issue()
    with pytest.raises(HomeAssistantError) as raised:
        await press_csv_update()
    assert raised.value.translation_key == "cache_update_failed"
    assert repairs.async_get_issue(DOMAIN, CSV_REGISTRY_STALE_ISSUE) is not None

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert manager._listeners == []
    reloaded_manager = get_shared_csv_manager(hass)
    assert len(reloaded_manager._listeners) == 2
    assert reloaded_manager.last_update == now
    assert reloaded_manager.registry_station_types() == ("Stradale",)
    assert dt_util.parse_datetime(timestamp_state()) == now
    assert not reloaded_manager._stations_cache
    assert not reloaded_manager._initialized
    assert await reloaded_manager.async_clear_cache()
    assert timestamp_state() == STATE_UNKNOWN
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert reloaded_manager._listeners == []


@pytest.mark.parametrize("registry_exists", [True, False])
async def test_hub_startup_restores_registry_metadata_with_fresh_station_cache(
    hass, monkeypatch, registry_exists
):
    entry = hub("123")
    entry.add_to_hass(hass)
    subentry_id = next(iter(entry.subentries))
    restored_at = dt_util.utcnow()
    store = Store(hass, 1, f"{DOMAIN}.{subentry_id}.data")
    await store.async_save(
        {
            "station_info": {"id": "123", "name": "Station 123"},
            "fuels": {},
            "services": [],
            "opening_hours": [],
            "last_update": restored_at.isoformat(),
        }
    )
    registry_updated_at = restored_at.replace(microsecond=0) - timedelta(hours=1)
    metadata = Path(hass.config.path(".storage", f"{DOMAIN}_cache_metadata.json"))

    def write_metadata():
        metadata.parent.mkdir(exist_ok=True)
        if registry_exists:
            metadata.with_name(f"{DOMAIN}_cache.json").write_text(
                json.dumps({"version": CACHE_VERSION, "fields": ["id"], "stations": [["123"]]})
            )
        metadata.write_text(
            json.dumps(
                {
                    "version": CACHE_VERSION,
                    "last_update": registry_updated_at.isoformat(),
                    "station_count": 1,
                    "station_types": ["Autostradale", "Stradale"],
                }
            )
        )

    await hass.async_add_executor_job(write_metadata)
    initialize = AsyncMock(
        side_effect=AssertionError("Fresh station cache must skip CSV initialization")
    )
    monkeypatch.setattr(CSVStationManager, "async_initialize", initialize)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.stations[subentry_id].coordinator
    assert coordinator.data["last_update"] == restored_at.isoformat()
    initialize.assert_not_called()
    manager = get_shared_csv_manager(hass)
    assert not manager._stations_cache
    timestamp_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{HUB_UNIQUE_ID}_csv_registry_last_update"
    )
    timestamp = hass.states.get(timestamp_id).state
    if registry_exists:
        assert manager.registry_status()["station_count"] == 1
        assert manager.registry_station_types() == ("Autostradale", "Stradale")
        assert dt_util.parse_datetime(timestamp) == registry_updated_at
    else:
        assert manager.registry_status()["station_count"] == 0
        assert manager.registry_station_types() == ()
        assert timestamp == STATE_UNKNOWN
        assert not await hass.async_add_executor_job(metadata.exists)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_hub_and_station_diagnostics_follow_refresh_and_expiry(hass, monkeypatch):
    await hass.config.async_set_time_zone("UTC")
    started = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    payload = _station_payload("123")
    payload["fuels"][0]["insertDate"] = (started - timedelta(hours=5, minutes=59)).isoformat()
    fetch = AsyncMock(return_value=payload)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data", fetch
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = hub("123")
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={CONF_CRON_EXPRESSION: "5 * * * *", CONF_PRICE_STALE_HOURS: 6}
    )
    subentry_id = next(iter(entry.subentries))
    registry = er.async_get(hass)
    ids = {}
    for platform, prefix, key, owner in (
        ("sensor", HUB_UNIQUE_ID, "last_refresh", None),
        ("sensor", HUB_UNIQUE_ID, "registry_station_count", None),
        ("sensor", HUB_UNIQUE_ID, "stale_prices_count", None),
        ("sensor", "123", "next_refresh", subentry_id),
        ("binary_sensor", "123", "using_cached_data", subentry_id),
    ):
        entity = registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{prefix}_{key}",
            config_entry=entry,
            config_subentry_id=owner,
            suggested_object_id=key,
        )
        ids[key] = entity.entity_id

    def state(key):
        return hass.states.get(ids[key]).state

    with freeze_time(started) as clock:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        station = entry.runtime_data.stations[subentry_id]
        ids["csv_registry_stale"] = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{HUB_UNIQUE_ID}_csv_registry_stale"
        )
        assert dt_util.parse_datetime(state("last_refresh")) == started
        assert dt_util.parse_datetime(state("next_refresh")) == started + timedelta(minutes=5)
        assert state("using_cached_data") == "off"
        assert state("stale_prices_count") == "0"

        manager = get_shared_csv_manager(hass)
        manager._cached_station_count = 42
        manager._async_set_last_update(
            started - timedelta(hours=CSV_UPDATE_INTERVAL) + timedelta(minutes=2)
        )
        assert state("registry_station_count") == "42"
        assert state("csv_registry_stale") == "off"

        clock.tick(timedelta(minutes=2))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert state("stale_prices_count") == "1"
        assert state("csv_registry_stale") == "on"

        fetch.side_effect = TimeoutError
        await station.coordinator.async_request_manual_refresh()
        await hass.async_block_till_done()
        assert state("using_cached_data") == "on"
        assert dt_util.parse_datetime(state("last_refresh")) == started

        fetch.side_effect = None
        clock.tick(timedelta(minutes=3))
        payload["fuels"][0]["insertDate"] = dt_util.utcnow().isoformat()
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert state("stale_prices_count") == "0"
        assert state("using_cached_data") == "off"
        assert dt_util.parse_datetime(state("last_refresh")) == dt_util.utcnow()
        assert dt_util.parse_datetime(state("next_refresh")) == started + timedelta(
            hours=1, minutes=5
        )

        assert await hass.config_entries.async_unload(entry.entry_id)
        assert station.schedule_listener is None
        assert manager._listeners == []


async def test_device_removal_protects_hub_and_configured_station(
    hass, hass_ws_client, monkeypatch
):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        AsyncMock(return_value=_station_payload("123")),
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    entry = hub("123")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.supports_remove_device

    registry = dr.async_get(hass)
    hub_device = registry.async_get_device_by_identifier((DOMAIN, HUB_UNIQUE_ID), entry.entry_id)
    station_device = registry.async_get_device_by_identifier((DOMAIN, "123"), entry.entry_id)
    assert hub_device is not None
    assert station_device is not None
    stale_device = registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "456")}
    )

    client = await hass_ws_client(hass)
    assert device_registry_commands.async_setup(hass)
    for device in (hub_device, station_device, stale_device):
        await client.send_json_auto_id(
            {"type": "config/device_registry/remove", "device_id": device.id}
        )
        response = await client.receive_json()
        if device == stale_device:
            assert response["success"]
            assert registry.async_get(device.id) is None
        else:
            assert not response["success"]
            assert "rejected by integration" in response["error"]["message"]
            assert registry.async_get(device.id) is not None


async def test_hub_boots_offline_with_v2_registry_cache(hass, aioclient_mock):
    entry = hub("123")
    entry.add_to_hass(hass)
    subentry_id = next(iter(entry.subentries))
    now = dt_util.utcnow()
    restored_station = {"id": "123", "name": "Station 123"}
    await Store(hass, 1, f"{DOMAIN}.{subentry_id}.data").async_save(
        {
            "station_info": restored_station,
            "fuels": {},
            "services": [],
            "opening_hours": [],
            "last_update": now.isoformat(),
        }
    )

    cache = Path(hass.config.path(".storage", f"{DOMAIN}_cache.json"))
    sidecar = Path(hass.config.path(".storage", f"{DOMAIN}_cache_metadata.json"))
    cached_station = {**restored_station, "brand": None, "station_type": "Stradale"}
    registry_updated_at = now - timedelta(hours=1)
    metadata = {
        "version": "2.0",
        "last_update": registry_updated_at.isoformat(),
        "station_count": 1,
        "station_types": ["Stradale"],
        "csv_etag": '"legacy"',
        "csv_last_modified": "Mon, 01 Jun 2026 00:00:00 GMT",
    }

    def write_cache():
        cache.parent.mkdir(exist_ok=True)
        cache.write_text(json.dumps({**metadata, "stations": {"123": cached_station}}))
        sidecar.write_text(json.dumps(metadata))

    def read_cache():
        return json.loads(cache.read_text()), json.loads(sidecar.read_text())

    await hass.async_add_executor_job(write_cache)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.stations[subentry_id].coordinator
    assert coordinator.data["station_info"] == restored_station

    manager = get_shared_csv_manager(hass)
    assert not manager._stations_cache
    assert manager.last_update == registry_updated_at
    assert manager.registry_status()["station_count"] == 1
    assert manager.registry_station_types() == ("Stradale",)

    snapshot = await manager.async_ensure_registry()
    assert [dict(station) for station in snapshot.stations] == [cached_station]
    payload, migrated_metadata = await hass.async_add_executor_job(read_cache)
    assert payload["version"] == migrated_metadata["version"] == CACHE_VERSION
    assert migrated_metadata == {**metadata, "version": CACHE_VERSION, "csv_separator": "|"}
    row = payload["stations"][0]
    assert isinstance(row, list)
    assert row[payload["fields"].index("id")] == "123"
    assert payload["fields"].index("operator") in payload["missing_fields"]["123"]
    assert not aioclient_mock.mock_calls
    assert await hass.config_entries.async_unload(entry.entry_id)
