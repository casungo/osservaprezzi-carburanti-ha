"""Focused config-flow regressions against real Home Assistant selectors."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import LocationSelector, SelectSelector

from custom_components.osservaprezzi_carburanti import config_flow, flow_discovery
from custom_components.osservaprezzi_carburanti.const import CONF_STATION_ID, DOMAIN
from tests.ha.test_hub import hub

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@pytest.mark.parametrize("home_latitude", [41.9, 91.0])
async def test_coordinate_selectors(
    hass: HomeAssistant,
    monkeypatch,
    home_latitude: float,
) -> None:
    """Check the real map selector and the suggested search circle."""
    hass.config.latitude = home_latitude
    hass.config.longitude = 12.5
    manager = MagicMock()
    manager.registry_station_types.return_value = ("Stradale", "Autostradale")
    monkeypatch.setattr(flow_discovery, "get_shared_csv_manager", lambda hass: manager)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "coordinates"},
    )

    assert result["type"] is FlowResultType.FORM
    fields = result["data_schema"].schema
    location = next(marker for marker in fields if marker.schema == "location")
    station_type = next(
        marker for marker in fields if marker.schema == config_flow.CONF_STATION_TYPE
    )
    assert isinstance(fields[location], LocationSelector)
    assert fields[location].config == {"radius": True}
    assert config_flow.CONF_RADIUS_KM not in fields
    if home_latitude == 41.9:
        suggested = location.description["suggested_value"]
        assert fields[location](suggested) == {
            "latitude": 41.9,
            "longitude": 12.5,
            "radius": config_flow.DEFAULT_RADIUS_KM * 1000,
        }
    else:
        assert location.description is None
    assert isinstance(fields[station_type], SelectSelector)
    assert fields[station_type].config["options"] == ["Stradale", "Autostradale"]
    assert fields[station_type].config["custom_value"] is True


async def test_reconfigure_duplicate_is_rejected_before_station_api(
    hass: HomeAssistant,
    monkeypatch,
) -> None:
    """Do not call MIMIT when the requested unique ID already exists."""
    entry = hub("123", "456")
    entry.add_to_hass(hass)
    subentry = next(s for s in entry.subentries.values() if s.unique_id == "123")
    validate_station = AsyncMock(return_value={"name": "Should not be used"})
    monkeypatch.setattr(flow_discovery, "_validate_station", validate_station)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "station"),
        context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
    )
    configure = hass.config_entries.subentries.async_configure
    result = await configure(result["flow_id"], {"next_step_id": "change_station"})
    result = await configure(result["flow_id"], {"next_step_id": "station_id"})
    result = await configure(result["flow_id"], {CONF_STATION_ID: "456"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert subentry.unique_id == "123"
    validate_station.assert_not_awaited()


async def test_capped_search_selection_uses_real_flow_handler(hass, monkeypatch):
    """Submit the extra capped-results step through Home Assistant's flow manager."""
    from custom_components.osservaprezzi_carburanti.csv_manager import RegistrySnapshot

    manager = MagicMock()
    manager.registry_station_types.return_value = ()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(
                {"id": "123", "name": "Alpha", "municipality": "Roma"},
                {"id": "456", "name": "Beta", "municipality": "Roma"},
            ),
            updated_at=None,
            is_stale=True,
        )
    )
    monkeypatch.setattr(flow_discovery, "get_shared_csv_manager", lambda hass: manager)
    monkeypatch.setattr(
        flow_discovery, "_validate_station", AsyncMock(return_value={"name": "Alpha"})
    )
    monkeypatch.setattr(hass.config_entries, "async_setup", AsyncMock(return_value=True))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "area"}
    )
    limit = 1
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"municipality": "Roma", "result_limit": limit}
    )
    assert result["step_id"] == "select_station"
    assert result["description_placeholders"]["result_limit"] == str(limit)
    selector = result["data_schema"].schema[CONF_STATION_ID]
    assert len(selector.config["options"]) == limit
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATION_ID: ["123"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {}
    assert next(iter(result["result"].subentries.values())).unique_id == "123"


async def test_repair_replaces_station_from_local_registry(hass: HomeAssistant, monkeypatch):
    """Complete a repair using a selectable registry result."""
    from homeassistant.components.repairs import DOMAIN as REPAIRS_DOMAIN
    from homeassistant.helpers import issue_registry
    from homeassistant.setup import async_setup_component

    from custom_components.osservaprezzi_carburanti.csv_manager import RegistrySnapshot

    assert await async_setup_component(hass, REPAIRS_DOMAIN, {})
    assert await async_setup_component(hass, DOMAIN, {})
    entry = hub("123", "456")
    entry.add_to_hass(hass)
    subentry = next(s for s in entry.subentries.values() if s.unique_id == "123")
    issue_id = f"station_not_found_{subentry.subentry_id}"
    issue_registry.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=issue_registry.IssueSeverity.ERROR,
        translation_key="station_not_found",
        data={"entry_id": entry.entry_id, "subentry_id": subentry.subentry_id},
    )

    manager = MagicMock()
    manager.registry_station_types.return_value = ()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(
                {"id": "456", "name": "Configured", "municipality": "Roma"},
                {"id": "789", "name": "Replacement", "municipality": "Roma"},
            ),
            updated_at=None,
            is_stale=False,
        )
    )
    monkeypatch.setattr(flow_discovery, "get_shared_csv_manager", lambda hass: manager)
    validate_station = AsyncMock(return_value={"name": "Verified replacement"})
    monkeypatch.setattr(flow_discovery, "_validate_station", validate_station)

    flow_manager = hass.data[REPAIRS_DOMAIN]["flow_manager"]
    result = await flow_manager.async_init(DOMAIN, data={"issue_id": issue_id})
    flow_id = result["flow_id"]
    placeholders = {"station": "Station 123", "station_id": "123"}
    assert result["description_placeholders"] == placeholders
    result = await flow_manager.async_configure(flow_id, {"next_step_id": "remove_station"})
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"] == placeholders
    flow_manager.async_abort(flow_id)

    result = await flow_manager.async_init(DOMAIN, data={"issue_id": issue_id})
    flow_id = result["flow_id"]
    result = await flow_manager.async_configure(flow_id, {"next_step_id": "replace_station"})
    assert result["menu_options"] == ["home", "coordinates", "zone", "area", "station_id"]
    result = await flow_manager.async_configure(flow_id, {"next_step_id": "area"})
    assert result["step_id"] == "area"
    result = await flow_manager.async_configure(flow_id, {"municipality": "Roma"})
    assert result["step_id"] == "select_station"
    selector = result["data_schema"].schema[CONF_STATION_ID]
    assert selector.config["multiple"] is False
    assert [option["value"] for option in selector.config["options"]] == ["789"]
    result = await flow_manager.async_configure(flow_id, {CONF_STATION_ID: "789"})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    validate_station.assert_awaited_once_with(hass, "789")
    replacement = entry.subentries[subentry.subentry_id]
    assert replacement.unique_id == "789"
    assert replacement.title == "Verified replacement"
    assert replacement.data == {**subentry.data, CONF_STATION_ID: "789"}
    assert issue_registry.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
