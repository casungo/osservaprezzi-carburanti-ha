"""Home Assistant contracts for the hub and station subentries."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.osservaprezzi_carburanti import (
    async_migrate_entry,
    config_flow,
    diagnostics,
    sensor,
)
from custom_components.osservaprezzi_carburanti.const import CONF_STATION_ID, DOMAIN, HUB_UNIQUE_ID
from custom_components.osservaprezzi_carburanti.csv_manager import CSVStationManager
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


async def test_migration_consolidates_registries(hass, monkeypatch):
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
            data={CONF_STATION_ID: value},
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
        entity = registry.async_get_or_create(
            "sensor", DOMAIN, f"{value}_Benzina_self", config_entry=entry, device_id=device.id
        )
        original.append((device.id, entity.entity_id))
    assert await async_migrate_entry(hass, entries[0])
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
    assert await hass.config_entries.async_setup(entries[0].entry_id)
    await hass.async_block_till_done()
    for value, (device_id, entity_id) in zip(("123", "456"), original, strict=True):
        subentry = next(s for s in entries[0].subentries.values() if s.unique_id == value)
        entity = registry.async_get(entity_id)
        assert entity.config_entry_id == entries[0].entry_id
        assert entity.config_subentry_id == subentry.subentry_id
        assert entity.device_id == device_id
        assert devices.async_get(device_id) is not None
    assert await hass.config_entries.async_unload(entries[0].entry_id)


async def test_subentry_add_and_reconfigure(hass, monkeypatch):
    entry = hub("123")
    entry.add_to_hass(hass)
    monkeypatch.setattr(
        config_flow, "_validate_station", AsyncMock(return_value={"name": "Station"})
    )
    monkeypatch.setattr(hass.config_entries, "async_reload", AsyncMock(return_value=True))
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
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "station"),
        context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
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
    assert subentry.data["price_stale_hours"] == 48
    assert subentry.data["cron_expression"] == "0 */6 * * *"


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
            "loaded": True,
            "station": config_diagnostics["stations"][subentry.subentry_id],
            "registry": hub_diagnostics["registry"],
        }
        assert station_diagnostics["station"]["data"][CONF_STATION_ID] == "**REDACTED**"
    cheapest = registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_benzina")
    average = registry.async_get_entity_id("sensor", DOMAIN, "market_average_benzina")
    assert cheapest
    assert average == legacy_average.entity_id
    assert registry.async_get(average).name == "My average"
    assert registry.async_get(average).device_id == hub_device.id
    assert registry.async_get(cheapest).device_id == hub_device.id
    assert registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_gpl") is None
    first, second = entry.runtime_data.stations.values()
    data = dict(second.coordinator.data)
    data["fuels"] = {"Benzina_self": {"price": 1.2}, "GPL_servito": {"price": 0.8}}
    second.coordinator.async_set_updated_data(data)
    await hass.async_block_till_done()
    assert float(hass.states.get(cheapest).state) == 1.2
    assert float(hass.states.get(average).state) == 1.499
    assert registry.async_get(cheapest).config_subentry_id is None
    assert first.coordinator is not second.coordinator
    gpl = registry.async_get_entity_id("sensor", DOMAIN, "market_cheapest_gpl")
    assert gpl
    assert float(hass.states.get(gpl).state) == 0.8
    second.coordinator.async_set_updated_data({**data, "fuels": {}})
    await hass.async_block_till_done()
    assert hass.states.get(gpl).state == STATE_UNAVAILABLE
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_hub_options_apply_on_reload_with_station_overrides(hass, monkeypatch):
    def served_payload(hass, station_id):
        payload = _station_payload(station_id)
        payload["fuels"][0]["insertDate"] = (dt_util.utcnow() - timedelta(hours=12)).isoformat()
        payload["fuels"].append({**payload["fuels"][0], "isSelf": False, "price": 1.9})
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
    previous_runtime = entry.runtime_data
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "cron_expression": "invalid",
        },
    )
    assert result["errors"] == {"cron_expression": "invalid_cron_expression"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "cron_expression": "0 6 * * *",
            "price_stale_hours": "48",
            "tracked_service_modes": ["served"],
            "tracked_fuels": ["Benzina"],
            "market_summary_fuels": ["Benzina", "Metano"],
            "market_summary_service_mode": "served",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data is not previous_runtime
    inherited, overridden = entry.runtime_data.stations.values()
    assert {**entry.options, **inherited.coordinator.subentry.data}[
        "cron_expression"
    ] == "0 6 * * *"
    assert {**entry.options, **overridden.coordinator.subentry.data}[
        "cron_expression"
    ] == "0 7 * * *"
    registry = er.async_get(hass)

    def state(unique_id):
        return hass.states.get(registry.async_get_entity_id("sensor", DOMAIN, unique_id))

    assert state("123_Benzina_self").state == STATE_UNAVAILABLE
    assert state("123_Benzina_servito").attributes["price_is_stale"] is False
    assert state("456_Benzina_self").attributes["price_is_stale"] is True
    assert state("market_cheapest_metano").state == STATE_UNAVAILABLE
    assert float(state("market_average_benzina").state) == 1.9
    assert state("market_average_benzina").attributes["stations_compared"] == 1

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "market_summary_exclude_stale": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert state("market_average_benzina").attributes["stations_compared"] == 2

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "market_summary_enabled": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert state("market_average_benzina").state == STATE_UNAVAILABLE
    assert state("123_Benzina_servito") is not None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_empty_hub_registers_device(hass, monkeypatch):
    monkeypatch.setattr(sensor, "MARKET_SUMMARY_FUELS", ())
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    entry = hub()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    devices = dr.async_get(hass)
    assert (
        devices.async_get_device_by_identifier((DOMAIN, HUB_UNIQUE_ID), entry.entry_id) is not None
    )
    assert not er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
