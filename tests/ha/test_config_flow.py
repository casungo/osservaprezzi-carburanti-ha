"""Config-flow contracts against a real Home Assistant instance."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, Mock
from zoneinfo import ZoneInfo

import pytest

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.osservaprezzi_carburanti import api, config_flow
from custom_components.osservaprezzi_carburanti.const import CONF_STATION_ID, DOMAIN
from custom_components.osservaprezzi_carburanti.csv_manager import RegistrySnapshot
from tests.ha.test_hub import hub, station

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def test_manual_station_id_path(hass: HomeAssistant, monkeypatch) -> None:
    """Keep manual station ID setup available from the initial menu."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == [
        "home",
        "coordinates",
        "zone",
        "area",
        "station_id",
    ]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "station_id"},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "station_id"

    validate_station = AsyncMock(return_value={"name": "Manual Station"})
    monkeypatch.setattr(config_flow, "_validate_station", validate_station)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_STATION_ID: "123"},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {}
    assert next(iter(result["result"].subentries.values())).data[CONF_STATION_ID] == "123"
    validate_station.assert_awaited_once_with(hass, "123")


async def test_manual_station_id_reports_shared_backoff(hass, monkeypatch) -> None:
    """Return a form error promptly while station requests are deferred."""
    session = MagicMock()
    monkeypatch.setattr(api, "async_get_clientsession", lambda _: session)
    await api._apply_rate_limit_backoff(hass, 300)

    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    await flow.async_configure(flow_id, {"next_step_id": "station_id"})
    async with asyncio.timeout(1):
        result = await flow.async_configure(flow_id, {CONF_STATION_ID: "123"})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "station_id"
    assert result["errors"] == {CONF_STATION_ID: "rate_limited"}
    session.get.assert_not_called()


@pytest.mark.parametrize(
    ("location_fields", "expected_error", "expected_radius_km"),
    [
        ({"radius": 3500}, "no_stations_found", 3.5),
        ({}, "no_stations_found", config_flow.DEFAULT_RADIUS_KM),
        ({"radius": 200_000}, "no_stations_found", 200),
        ({"radius": 0}, "invalid_radius", None),
        ({"radius": 200_001}, "invalid_radius", None),
        ({"latitude": 91, "radius": 200_001}, "invalid_location", None),
    ],
)
async def test_coordinates_search_radius(
    hass, monkeypatch, location_fields, expected_error, expected_radius_km
):
    """Send the map circle through HA validation and verify the local search radius."""
    manager = MagicMock()
    manager.registry_station_types.return_value = ()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(stations=(), updated_at=None, is_stale=False)
    )
    monkeypatch.setattr(config_flow, "get_shared_csv_manager", lambda hass: manager)
    search = Mock(wraps=config_flow.find_nearby_stations)
    monkeypatch.setattr(config_flow, "find_nearby_stations", search)

    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    await flow.async_configure(flow_id, {"next_step_id": "coordinates"})
    location = {"latitude": 41.9, "longitude": 12.5, **location_fields}
    result = await flow.async_configure(flow_id, {"location": location})

    assert result["step_id"] == "coordinates"
    location_field = next(
        field for field in result["data_schema"].schema if field.schema == "location"
    )
    assert location_field.description["suggested_value"] == location
    assert result["errors"] == {"base": expected_error}
    if expected_radius_km is None:
        search.assert_not_called()
    else:
        assert search.call_args.kwargs["radius_km"] == expected_radius_km


async def test_nearby_home_path_adds_selected_stations(
    hass: HomeAssistant,
    monkeypatch,
) -> None:
    """Discover locally and create one entry for each selected station."""
    hass.config.latitude = 41.9
    hass.config.longitude = 12.5
    manager = MagicMock()
    manager.registry_station_types.return_value = ()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(
                {
                    "id": "456",
                    "name": "Nearby Station",
                    "brand": "Brand",
                    "address": "Via Roma 1",
                    "latitude": 41.901,
                    "longitude": 12.5,
                },
                {
                    "id": "789",
                    "name": "Second Station",
                    "latitude": 41.902,
                    "longitude": 12.5,
                },
            ),
            updated_at=datetime(2026, 7, 28, tzinfo=UTC),
            is_stale=False,
        )
    )
    monkeypatch.setattr(config_flow, "get_shared_csv_manager", lambda hass: manager)
    validate_station = AsyncMock(
        side_effect=[{"name": "Nearby Station"}, {"name": "Second Station"}]
    )
    monkeypatch.setattr(config_flow, "_validate_station", validate_station)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "home"},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "home"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            config_flow.CONF_RADIUS_KM: 3.5,
            config_flow.CONF_ADVANCED_FILTERS: {config_flow.CONF_RESULT_LIMIT: 7},
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select_station"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_STATION_ID: ["456", "789"]},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {}
    entry = result["result"]
    assert entry.unique_id == "hub"
    assert {subentry.unique_id for subentry in entry.subentries.values()} == {"456", "789"}
    manager.async_ensure_registry.assert_awaited_once_with(allow_stale=True)
    assert validate_station.await_args_list == [
        ((hass, "456"),),
        ((hass, "789"),),
    ]


async def test_reconfigure_changes_station_in_place(
    hass: HomeAssistant,
    monkeypatch,
) -> None:
    """Use Home Assistant's reconfigure contract without creating a new entry."""
    entry = hub("123")
    entry.add_to_hass(hass)
    subentry = next(iter(entry.subentries.values()))
    original_settings = {
        "cron_expression": "0 6 * * *",
        "price_stale_hours": 48,
        "tracked_fuels": ["HVO"],
        "tracked_service_modes": ["served"],
    }
    hass.config_entries.async_update_subentry(
        entry, subentry, data={CONF_STATION_ID: "123", **original_settings}
    )
    manager = MagicMock()
    manager.registry_station_types.return_value = ()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(
                {"id": "123", "name": "Current", "municipality": "Roma"},
                {"id": "456", "name": "Replacement", "municipality": "Roma"},
            ),
            updated_at=datetime.now(UTC),
            is_stale=False,
        )
    )
    monkeypatch.setattr(config_flow, "get_shared_csv_manager", lambda hass: manager)
    validate_station = AsyncMock(return_value={"name": "New Station"})
    monkeypatch.setattr(config_flow, "_validate_station", validate_station)
    monkeypatch.setattr(hass.config_entries, "async_reload", AsyncMock(return_value=True))
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "station"),
        context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["station_settings", "change_station"]
    configure = hass.config_entries.subentries.async_configure
    result = await configure(result["flow_id"], {"next_step_id": "change_station"})
    assert result["menu_options"] == ["home", "coordinates", "zone", "area", "station_id"]
    result = await configure(result["flow_id"], {"next_step_id": "area"})
    result = await configure(result["flow_id"], {"municipality": "Roma"})
    assert result["step_id"] == "select_station"
    selector = next(iter(result["data_schema"].schema.values()))
    assert selector.config["multiple"] is False
    assert [option["value"] for option in selector.config["options"]] == ["456"]
    result = await configure(result["flow_id"], {CONF_STATION_ID: "456"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert subentry.data == {CONF_STATION_ID: "456", **original_settings}
    assert len(entry.subentries) == 1
    validate_station.assert_awaited_once_with(hass, "456")
    assert subentry.unique_id == "456"
    assert subentry.title == "New Station"


def _suggestions(result) -> dict:
    """Read suggestions as Home Assistant's frontend receives them."""
    schema = result["data_schema"] if isinstance(result, dict) else result
    return {
        marker.schema: marker.description["suggested_value"]
        for marker in schema.schema
        if marker.description and "suggested_value" in marker.description
    }


async def test_area_retry_preserves_fields_and_excludes_configured(hass, monkeypatch) -> None:
    """Keep the user's filters and selections through a temporary API failure."""
    existing = hub("123")
    existing.add_to_hass(hass)
    snapshot = RegistrySnapshot(
        stations=tuple(
            {"id": station_id, "name": f"Station {station_id}", "municipality": "Roma"}
            for station_id in ("123", "456")
        ),
        updated_at=datetime.now(UTC),
        is_stale=False,
    )
    manager = MagicMock()
    manager.registry_station_types.return_value = ()
    manager.async_ensure_registry = AsyncMock(return_value=snapshot)
    monkeypatch.setattr(config_flow, "get_shared_csv_manager", lambda hass: manager)
    result = await hass.config_entries.subentries.async_init(
        (existing.entry_id, "station"), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "area"}
    )
    values = {
        "municipality": "Unknown",
        "advanced_filters": {"text_filter": "", "result_limit": 9},
    }
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], values)
    assert result["errors"] == {"base": "no_stations_found"}
    assert _suggestions(result)["municipality"] == "Unknown"
    assert (
        _suggestions(result["data_schema"].schema["advanced_filters"].schema)["result_limit"] == 9
    )

    values["municipality"] = "Roma"
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], values)
    selector = next(iter(result["data_schema"].schema.values()))
    assert [option["value"] for option in selector.config["options"]] == ["456"]
    validate = AsyncMock(side_effect=config_flow.CannotConnect("offline"))
    monkeypatch.setattr(config_flow, "_validate_station", validate)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: ["456"]}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    assert _suggestions(result)[CONF_STATION_ID] == ["456"]

    from types import MappingProxyType

    from homeassistant.config_entries import ConfigSubentry

    payload = station("456")
    payload["data"] = MappingProxyType(payload["data"])
    hass.config_entries.async_add_subentry(existing, ConfigSubentry(**payload))
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: ["456"]}
    )
    assert result["step_id"] == "area"
    assert result["errors"] == {"base": "all_stations_configured"}
    assert _suggestions(result)["municipality"] == "Roma"
    assert (
        _suggestions(result["data_schema"].schema["advanced_filters"].schema)["result_limit"] == 9
    )
    validate.assert_awaited_once()


@pytest.mark.parametrize("cron_expression", ["0 6 * * *", "0 8 * * 1-5"])
async def test_custom_cron_validation(hass, monkeypatch, cron_expression) -> None:
    """Reject invalid cron and retain station options until a valid update."""
    entry = hub("123")
    entry.add_to_hass(hass)
    subentry = next(iter(entry.subentries.values()))
    hass.config_entries.async_update_subentry(
        entry,
        subentry,
        data={
            CONF_STATION_ID: "123",
            "tracked_service_modes": ["servito"],
            "tracked_fuels": ["Premium"],
        },
    )
    entry.runtime_data = MagicMock(
        stations={
            subentry.subentry_id: MagicMock(
                coordinator=MagicMock(data={"fuels": {"hvo_servito": {}}})
            )
        }
    )
    with monkeypatch.context() as clock:
        rome = ZoneInfo("Europe/Rome")
        clock.setattr(config_flow.dt_util, "DEFAULT_TIME_ZONE", rome)
        clock.setattr(config_flow.dt_util, "now", lambda: datetime(2026, 10, 19, 6, tzinfo=rome))
        monkeypatch.setattr(hass.config_entries, "async_reload", AsyncMock(return_value=True))
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, "station"),
            context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
        )
        configure = hass.config_entries.subentries.async_configure
        result = await configure(result["flow_id"], {"next_step_id": "station_settings"})
        assert result["description_placeholders"] == {"next_run": "2026-10-19 08:30 CEST"}
        fields = {
            marker.schema: (marker.default(), getattr(selector, "config", {}))
            for marker, selector in result["data_schema"].schema.items()
        }
        assert fields["refresh_schedule"][0] == "daily"
        assert fields["refresh_schedule"][1]["translation_key"] == "refresh_schedule"
        assert fields["price_stale_hours"][1]["translation_key"] == "price_stale_hours"
        saved_modes, modes = fields["tracked_service_modes"]
        assert saved_modes == ["served"]
        assert modes["options"] == ["self", "served"]
        assert modes["translation_key"] == "service_mode"
        saved_fuels, fuels = fields["tracked_fuels"]
        assert saved_fuels == ["Premium"]
        assert set(fuels["options"]) == {"Premium", "Benzina", "Gasolio", "GPL", "Metano", "HVO"}
        assert fuels["multiple"]
        assert fuels["custom_value"]
        original = dict(subentry.data)
        result = await configure(
            result["flow_id"],
            {
                "refresh_schedule": "custom",
                "price_stale_hours": "72",
                "tracked_fuels": [" Premium ", " HVO ", "hvo", "   "],
                "tracked_service_modes": ["served"],
            },
        )
        assert result["step_id"] == "custom_cron"
        assert result["description_placeholders"]["next_runs"].split(" · ") == [
            "2026-10-19 08:30 CEST",
            "2026-10-20 08:30 CEST",
            "2026-10-21 08:30 CEST",
        ]
        result = await configure(result["flow_id"], {"cron_expression": "bad"})
        assert result["errors"] == {"cron_expression": "invalid_cron_expression"}
        assert _suggestions(result)["cron_expression"] == "bad"
        assert subentry.data == original
        result = await configure(result["flow_id"], {"cron_expression": cron_expression})
    assert result["type"] is FlowResultType.ABORT
    assert subentry.data["cron_expression"] == cron_expression
    assert subentry.data["price_stale_hours"] == 72
    assert subentry.data["tracked_fuels"] == ["Premium", "HVO"]
    assert subentry.data["tracked_service_modes"] == ["served"]


async def test_station_settings_inherit_hub_options(hass, monkeypatch) -> None:
    """Persist only station overrides and inherit future Hub changes after a reset."""
    entry = hub("123")
    entry.add_to_hass(hass)
    subentry = next(iter(entry.subentries.values()))
    hub_options = {
        "cron_expression": "0 7 * * *",
        "price_stale_hours": 48,
        "tracked_fuels": ["Benzina", "Gasolio"],
        "tracked_service_modes": ["self", "served"],
    }
    hass.config_entries.async_update_entry(entry, options=hub_options)
    monkeypatch.setattr(hass.config_entries, "async_reload", AsyncMock(return_value=True))
    with monkeypatch.context() as clock:
        rome = ZoneInfo("Europe/Rome")
        clock.setattr(config_flow.dt_util, "DEFAULT_TIME_ZONE", rome)
        clock.setattr(config_flow.dt_util, "now", lambda: datetime(2026, 10, 19, 6, tzinfo=rome))
        flows = hass.config_entries.subentries

        async def station_settings():
            menu = await flows.async_init(
                (entry.entry_id, "station"),
                context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
            )
            return await flows.async_configure(
                menu["flow_id"], {"next_step_id": "station_settings"}
            )

        def defaults(form):
            return {marker.schema: marker.default() for marker in form["data_schema"].schema}

        async def save_stale_hours(form, hours):
            fields = defaults(form)
            fields["price_stale_hours"] = hours
            for key in ("tracked_fuels", "tracked_service_modes"):
                fields[key] = fields[key][::-1]
            cron_form = await flows.async_configure(form["flow_id"], fields)
            assert cron_form["step_id"] == "custom_cron"
            assert defaults(cron_form) == {"cron_expression": "0 7 * * *", "preview_cron": False}
            assert cron_form["description_placeholders"]["next_runs"].startswith(
                "2026-10-19 07:00 CEST"
            )
            result = await flows.async_configure(cron_form["flow_id"], defaults(cron_form))
            assert result["type"] is FlowResultType.ABORT
            await hass.async_block_till_done()

        form = await station_settings()
        assert defaults(form) == {
            "custom_name": "",
            "refresh_schedule": "custom",
            "price_stale_hours": "48",
            "tracked_fuels": ["Benzina", "Gasolio"],
            "tracked_service_modes": ["self", "served"],
            "custom_holidays": [],
        }
        assert form["description_placeholders"] == {"next_run": "2026-10-19 07:00 CEST"}
        await save_stale_hours(form, "72")
        assert subentry.data == {CONF_STATION_ID: "123", "price_stale_hours": 72}

        form = await station_settings()
        assert defaults(form)["price_stale_hours"] == "72"
        await save_stale_hours(form, "48")
        assert subentry.data == {CONF_STATION_ID: "123"}

        hass.config_entries.async_update_entry(
            entry,
            options={**hub_options, "cron_expression": "0 */6 * * *", "price_stale_hours": 24},
        )
        form = await station_settings()
        assert defaults(form)["price_stale_hours"] == "24"
        assert defaults(form)["refresh_schedule"] == "every_six_hours"
        assert form["description_placeholders"] == {"next_run": "2026-10-19 12:00 CEST"}


async def test_docker_probe_accepts_all_configured_search_results(hass, monkeypatch) -> None:
    """Keep the Docker regression compatible with the duplicate-free selectors."""
    from scripts import ha_docker_probe as probe

    hass.config.latitude = probe.ROME[config_flow.CONF_LATITUDE]
    hass.config.longitude = probe.ROME[config_flow.CONF_LONGITUDE]
    hub("123").add_to_hass(hass)
    manager = MagicMock()
    manager.registry_station_types.return_value = ()
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(
                {
                    "id": "123",
                    "name": "Station",
                    "municipality": "Roma",
                    "province": "RM",
                    "latitude": hass.config.latitude,
                    "longitude": hass.config.longitude,
                },
            ),
            updated_at=datetime.now(UTC),
            is_stale=False,
        )
    )
    manager.async_stations_for_province = AsyncMock(
        side_effect=lambda snapshot, _: snapshot.stations
    )
    monkeypatch.setattr(config_flow, "get_shared_csv_manager", lambda hass: manager)
    await probe._exercise_home_path(hass, require_multi=True)
    await probe._exercise_coordinates_path(hass)
    await probe._exercise_area_path(hass)
    assert not hass.config_entries.flow.async_progress()
    assert not hass.config_entries.subentries.async_progress()
