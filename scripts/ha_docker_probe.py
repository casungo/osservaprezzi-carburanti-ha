"""Run state and config-flow assertions inside a real Home Assistant process."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import LocationSelector

from custom_components.osservaprezzi_carburanti.config_flow import (
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MUNICIPALITY,
    CONF_PROVINCE,
    CONF_RADIUS_KM,
    CONF_REFRESH_SCHEDULE,
    CONF_RESULT_LIMIT,
)
from custom_components.osservaprezzi_carburanti.const import (
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    SERVICE_COMPARE_STATIONS,
    SERVICE_REFRESH_PRICES,
    SERVICE_SEARCH_REGISTRY,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
PROBE_DOMAIN = "ha_docker_probe"
ROME = {CONF_LATITUDE: 41.9028, CONF_LONGITUDE: 12.4964}
LIVED_HISTORY_DAYS = 14


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Start the probe after Home Assistant has loaded all integrations."""
    settings = config.get(PROBE_DOMAIN, {})
    hass.async_create_background_task(_run_probe(hass, settings), name="ha_docker_state_probe")
    return True


async def _run_probe(hass: HomeAssistant, settings: dict[str, Any]) -> None:
    """Run one fresh or persisted-profile probe and write its result."""
    profile = str(settings.get("profile", "unknown"))
    station_ids = [str(value) for value in settings.get("station_ids", [])]
    try:
        await _wait_for_started(hass)
        if profile == "builder":
            result = await _build_lived_profile(hass, station_ids)
        else:
            result = await _exercise_profile(hass, profile, station_ids)
        await _write_result(hass, {"status": "passed", "profile": profile, **result})
    except Exception as err:
        _LOGGER.exception("Home Assistant Docker state probe failed for %s", profile)
        await _write_result(
            hass,
            {
                "status": "failed",
                "profile": profile,
                "error": f"{type(err).__name__}: {err}",
            },
        )


async def _wait_for_started(hass: HomeAssistant) -> None:
    """Wait until Home Assistant has finished its startup sequence."""
    if str(getattr(hass, "state", "")).lower().split(".")[-1] == "running":
        return
    started = asyncio.Event()
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, lambda _event: started.set())
    await asyncio.wait_for(started.wait(), timeout=120)


async def _exercise_profile(
    hass: HomeAssistant,
    profile: str,
    station_ids: list[str],
) -> dict[str, Any]:
    """Exercise setup flows, persisted entries, entity state, and services."""
    if profile not in {"fresh", "lived", "upgrade", "outage", "recovery"}:
        raise AssertionError(f"Unknown probe profile: {profile}")
    if not station_ids:
        raise AssertionError("The Docker probe has no station IDs")

    existing_before = _configured_station_ids(hass)
    if profile == "fresh" and existing_before:
        raise AssertionError(f"Fresh profile already has config entries: {existing_before}")
    if profile != "fresh" and not existing_before:
        raise AssertionError(f"{profile} profile did not restore any config entries")

    if profile == "outage":
        configured_ids = sorted(existing_before)
        state_summary = await _wait_for_station_states(hass, configured_ids, timeout_seconds=30)
        return {
            "configured_station_ids": configured_ids,
            "state_summary": state_summary,
            "upstream": "blocked",
        }

    if profile == "recovery":
        configured_ids = sorted(existing_before)
        before_summary = await _wait_for_station_states(hass, configured_ids, timeout_seconds=30)
        await _exercise_services(hass, configured_ids[0])
        after_summary = await _wait_for_station_states(hass, configured_ids)
        return {
            "configured_station_ids": configured_ids,
            "outage_state_summary": before_summary,
            "recovery_state_summary": after_summary,
            "upstream": "restored",
        }

    if profile == "fresh":
        await _exercise_home_path(hass, require_multi=True)
        home_station_ids = _configured_station_ids(hass)
        manual_id = next(
            (sid for sid in station_ids if sid not in home_station_ids), station_ids[0]
        )
        if manual_id not in home_station_ids:
            await _exercise_manual_path(hass, manual_id, expect_new=True)
        await _exercise_manual_path(hass, manual_id, expect_new=False)
    else:
        await _exercise_manual_path(hass, station_ids[0], expect_new=False)
        await _exercise_home_path(hass, require_multi=True)
    await _exercise_coordinates_path(hass)
    await _exercise_area_path(hass)

    configured_ids = sorted(_configured_station_ids(hass))
    if not configured_ids:
        raise AssertionError("No configured stations after exercising the flows")
    state_summary = await _wait_for_station_states(hass, configured_ids)
    await _exercise_station_settings(hass, configured_ids[0])
    _assert_v3_hub_and_entities(hass, configured_ids)
    await _exercise_services(hass, configured_ids[0])
    reload_summary = await _exercise_reload(hass, configured_ids[0])
    return {
        "configured_station_ids": configured_ids,
        "state_summary": state_summary,
        "reload": reload_summary,
    }


async def _exercise_station_settings(hass: HomeAssistant, station_id: str) -> None:
    """Change and restore the stale-price threshold through a loaded Hub's flow."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    subentry = next(s for s in entry.subentries.values() if s.unique_id == station_id)
    original_data = dict(subentry.data)
    hub_hours = entry.options.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS)
    original_hours = original_data.get(CONF_PRICE_STALE_HOURS, hub_hours)
    changed_hours = 48 if original_hours != 48 else 24
    flows = hass.config_entries.subentries
    for stale_hours in (changed_hours, original_hours):
        _assert(entry.state is ConfigEntryState.LOADED, "Hub is not loaded for reconfiguration")
        runtime = entry.runtime_data
        result = await flows.async_init(
            (entry.entry_id, subentry.subentry_type),
            context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry.subentry_id},
        )
        flow_id = result["flow_id"]
        result = await flows.async_configure(flow_id, {"next_step_id": "station_settings"})
        _assert(result.get("step_id") == "station_settings", f"Station settings form: {result}")
        schema = result["data_schema"]
        assert schema is not None
        settings = schema({CONF_PRICE_STALE_HOURS: str(stale_hours)})
        result = await flows.async_configure(flow_id, settings)
        if settings[CONF_REFRESH_SCHEDULE] == "custom":
            _assert(result.get("step_id") == "custom_cron", f"Custom cron form: {result}")
            schema = result["data_schema"]
            assert schema is not None
            result = await flows.async_configure(flow_id, schema({}))
        _assert(
            result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful",
            f"Station settings reconfigure: {result}",
        )
        await hass.async_block_till_done()
        _assert(
            entry.state is ConfigEntryState.LOADED and entry.runtime_data is not runtime,
            "Hub did not reload after reconfiguring station settings",
        )
        current_data = entry.subentries[subentry.subentry_id].data
        _assert(
            current_data.get(CONF_PRICE_STALE_HOURS, hub_hours) == stale_hours,
            "Station threshold did not update",
        )
    _assert(current_data == original_data, "Original station settings were not restored")


async def _build_lived_profile(hass: HomeAssistant, station_ids: list[str]) -> dict[str, Any]:
    """Create an aged profile using real HA storage and the real integration."""
    if not station_ids:
        raise AssertionError("The lived-profile builder has no station IDs")

    existing = _configured_station_ids(hass)
    if not existing:
        for station_id in station_ids:
            await _create_station(hass, station_id)
        existing = _configured_station_ids(hass)
    _assert(set(station_ids).issubset(existing), f"Builder stations missing: {existing}")

    configured_ids = sorted(existing)
    await _wait_for_station_states(hass, configured_ids)
    entity_ids = sorted(
        entity.entity_id
        for entity in er.async_get(hass).entities.values()
        if entity.platform == DOMAIN
        and entity.domain in {"sensor", "binary_sensor"}
        and entity.device_class != "timestamp"
        and entity.original_device_class != "timestamp"
        and any(str(entity.unique_id).startswith(f"{station_id}_") for station_id in configured_ids)
    )
    _assert(bool(entity_ids), "Builder found no integration entities")

    for day_offset in reversed(range(LIVED_HISTORY_DAYS)):
        timestamp = time.time() - day_offset * 86400
        for index, entity_id in enumerate(entity_ids):
            current = hass.states.get(entity_id)
            attributes = dict(current.attributes) if current else {}
            attributes.update({"lived_fixture": True, "lived_day": LIVED_HISTORY_DAYS - day_offset})
            hass.states.async_set(
                entity_id,
                _fixture_state(entity_id, index, day_offset),
                attributes,
                force_update=True,
                timestamp=timestamp + index / 1000,
            )

    await hass.async_block_till_done()
    await asyncio.sleep(2)
    metadata_path = Path(hass.config.path("lived-profile-builder.json"))
    metadata = await hass.async_add_executor_job(_read_json, metadata_path)
    boot_count = int(metadata.get("boot_count", 0)) + 1
    await hass.async_add_executor_job(
        _write_json,
        metadata_path,
        {"boot_count": boot_count, "history_days": LIVED_HISTORY_DAYS},
    )
    return {
        "configured_station_ids": configured_ids,
        "boot_count": boot_count,
        "history_requested": {
            "days": LIVED_HISTORY_DAYS,
            "entity_count": len(entity_ids),
        },
    }


async def _create_station(hass: HomeAssistant, station_id: str) -> None:
    """Create one config entry through Home Assistant's real flow manager."""
    result = await _start_flow(hass)
    _assert(result["type"] is FlowResultType.MENU, f"builder menu: {result}")
    result = await _configure(hass, result["flow_id"], {"next_step_id": "station_id"})
    _assert(result["type"] is FlowResultType.FORM, f"builder station form: {result}")
    result = await _configure(hass, result["flow_id"], {CONF_STATION_ID: station_id})
    _assert(result["type"] is FlowResultType.CREATE_ENTRY, f"builder station create: {result}")


def _fixture_state(entity_id: str, index: int, day_offset: int) -> str:
    """Return a valid synthetic state while retaining binary state shapes."""
    if entity_id.startswith("binary_sensor."):
        return "on" if (index + day_offset) % 2 else "off"
    return f"{1.40 + ((index + day_offset) % 9) / 100:.2f}"


def _read_json(path: Path) -> dict[str, Any]:
    """Read a small builder marker file."""
    if not path.is_file():
        return {}
    return cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write a small builder marker file."""
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


async def _exercise_manual_path(
    hass: HomeAssistant,
    station_id: str,
    *,
    expect_new: bool,
) -> None:
    """Exercise direct station-ID setup and duplicate protection."""
    result = await _start_flow(hass)
    _assert(result["type"] is FlowResultType.MENU, f"manual menu: {result}")
    result = await _configure(hass, result["flow_id"], {"next_step_id": "station_id"})
    _assert(result["type"] is FlowResultType.FORM, f"manual form: {result}")
    result = await _configure(hass, result["flow_id"], {CONF_STATION_ID: station_id})
    if expect_new:
        _assert(result["type"] is FlowResultType.CREATE_ENTRY, f"manual create: {result}")
    else:
        _assert(
            result["type"] is FlowResultType.ABORT and result.get("reason") == "already_configured",
            f"manual duplicate: {result}",
        )


async def _exercise_home_path(hass: HomeAssistant, *, require_multi: bool) -> None:
    """Exercise Home discovery, custom radius/limit, multi-select, and duplicates."""
    flow_id, result = await _search(
        hass,
        "home",
        {CONF_RADIUS_KM: 20, CONF_RESULT_LIMIT: 2},
    )
    if result.get("errors", {}).get("base") == "all_stations_configured":
        _flow_manager(hass, flow_id).async_abort(flow_id)
        return
    options = _selector_options(result)
    _assert(bool(options), f"home returned no candidates: {result}")
    selected = [
        station_id for station_id in options if station_id not in _configured_station_ids(hass)
    ]
    subentry = _flow_manager(hass, flow_id) is hass.config_entries.subentries
    if require_multi and not subentry and not _configured_station_ids(hass):
        _assert(len(selected) >= 2, f"home returned fewer than two candidates: {result}")
    creating = bool(selected) if subentry else len(selected) >= 2
    if subentry:
        selected = selected[:1]
    if require_multi and creating:
        selected = selected[:2]
    else:
        selected = selected[:2] if not require_multi else options[:2]
    result = await _configure(
        hass,
        flow_id,
        {CONF_STATION_ID: selected if len(selected) > 1 else selected[0]},
    )
    if creating:
        _assert(result["type"] is FlowResultType.CREATE_ENTRY, f"home selection: {result}")
    else:
        _assert(
            result["type"] is FlowResultType.FORM
            and result.get("errors", {}).get("base") == "already_configured",
            f"home duplicate selection: {result}",
        )

    duplicate_flow_id, duplicate_result = await _search(
        hass,
        "home",
        {CONF_RADIUS_KM: 20, CONF_RESULT_LIMIT: 2},
    )
    if duplicate_result.get("errors", {}).get("base") == "all_stations_configured":
        _flow_manager(hass, duplicate_flow_id).async_abort(duplicate_flow_id)
        return
    duplicate_options = _selector_options(duplicate_result)
    if not set(selected).intersection(duplicate_options):
        _assert(
            not set(duplicate_options).intersection(_configured_station_ids(hass)),
            f"home still offers configured stations: {duplicate_result}",
        )
        _flow_manager(hass, duplicate_flow_id).async_abort(duplicate_flow_id)
        return
    duplicate_ids = [station_id for station_id in selected if station_id in duplicate_options]
    _assert(bool(duplicate_ids), f"home duplicate candidates disappeared: {duplicate_result}")
    duplicate = await _configure(
        hass,
        duplicate_flow_id,
        {
            CONF_STATION_ID: duplicate_ids[0]
            if _flow_manager(hass, duplicate_flow_id) is hass.config_entries.subentries
            else duplicate_ids
        },
    )
    _assert(
        duplicate["type"] is FlowResultType.FORM
        and duplicate.get("errors", {}).get("base") == "already_configured",
        f"home duplicate skip: {duplicate}",
    )


async def _exercise_coordinates_path(hass: HomeAssistant) -> None:
    """Exercise manual coordinates and a one-result custom-radius search."""
    flow_id, result = await _search(
        hass,
        "coordinates",
        {
            "location": {**ROME, "radius": 200_000},
            CONF_RESULT_LIMIT: 1,
        },
    )
    if result.get("errors", {}).get("base") == "all_stations_configured":
        _flow_manager(hass, flow_id).async_abort(flow_id)
        return
    options = _selector_options(result)
    _assert(len(options) <= 1 and bool(options), f"coordinates limit failed: {result}")
    selected = options[0]
    result = await _configure(
        hass,
        flow_id,
        {
            CONF_STATION_ID: selected
            if _flow_manager(hass, flow_id) is hass.config_entries.subentries
            else [selected]
        },
    )
    if result["type"] is FlowResultType.FORM:
        _assert(
            result.get("errors", {}).get("base") == "already_configured",
            f"coordinates duplicate: {result}",
        )
    else:
        _assert(result["type"] is FlowResultType.CREATE_ENTRY, f"coordinates: {result}")


async def _exercise_area_path(hass: HomeAssistant) -> None:
    """Exercise municipality/province discovery and its result limit."""
    flow_id, result = await _search(
        hass,
        "area",
        {
            CONF_MUNICIPALITY: "Roma",
            CONF_PROVINCE: "RM",
            CONF_RESULT_LIMIT: 1,
        },
    )
    if result.get("errors", {}).get("base") == "all_stations_configured":
        _flow_manager(hass, flow_id).async_abort(flow_id)
        return
    options = _selector_options(result)
    _assert(len(options) <= 1 and bool(options), f"area limit failed: {result}")
    result = await _configure(
        hass,
        flow_id,
        {
            CONF_STATION_ID: options[0]
            if _flow_manager(hass, flow_id) is hass.config_entries.subentries
            else [options[0]]
        },
    )
    if result["type"] is FlowResultType.FORM:
        _assert(
            result.get("errors", {}).get("base") == "already_configured",
            f"area duplicate: {result}",
        )
    else:
        _assert(result["type"] is FlowResultType.CREATE_ENTRY, f"area: {result}")


async def _search(
    hass: HomeAssistant,
    step: str,
    user_input: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Start one real Home Assistant config flow and run a search step."""
    result = await _start_flow(hass)
    _assert(result["type"] is FlowResultType.MENU, f"{step} menu: {result}")
    result = await _configure(hass, result["flow_id"], {"next_step_id": step})
    _assert(result["type"] is FlowResultType.FORM, f"{step} form: {result}")
    if step in {"home", "coordinates"}:
        _assert_nearby_schema(result)
    result = await _configure(hass, result["flow_id"], user_input)
    _assert(
        result["type"] is FlowResultType.FORM
        and (
            str(result.get("step_id", "")).startswith("select_station")
            or (
                result.get("step_id") == step
                and result.get("errors", {}).get("base") == "all_stations_configured"
            )
        ),
        f"{step} search: {result}",
    )
    return result["flow_id"], result


async def _start_flow(hass: HomeAssistant) -> dict[str, Any]:
    """Start a subentry flow when a hub already exists."""
    hub = next(
        (
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.version >= 3 and not entry.data.get("_migrated_to_hub")
        ),
        None,
    )
    if hub is not None:
        return dict(
            await hass.config_entries.subentries.async_init(
                (hub.entry_id, "station"), context={"source": SOURCE_USER}
            )
        )
    return dict(await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER}))


def _flow_manager(hass: HomeAssistant, flow_id: str) -> Any:
    """Find the manager owning an active flow."""
    manager = hass.config_entries.subentries
    if any(flow["flow_id"] == flow_id for flow in manager.async_progress()):
        return manager
    return hass.config_entries.flow


async def _configure(
    hass: HomeAssistant,
    flow_id: str,
    user_input: dict[str, Any],
) -> dict[str, Any]:
    """Configure a flow and return its real Home Assistant result."""
    return cast(
        "dict[str, Any]", await _flow_manager(hass, flow_id).async_configure(flow_id, user_input)
    )


def _assert_nearby_schema(result: dict[str, Any]) -> None:
    """Check the native selector bounds used by nearby searches."""
    if result["step_id"] == "home":
        radius = _schema_validator(result, CONF_RADIUS_KM)
        radius_config = getattr(radius, "config", None)
        _assert(
            radius_config is not None
            and _config_value(radius_config, "min") == 0.1
            and _config_value(radius_config, "max") == 200
            and _config_value(radius_config, "step") == 0.1,
            f"invalid radius selector: {radius_config}",
        )
    else:
        location = _schema_validator(result, "location")
        _assert(
            isinstance(location, LocationSelector) and location.config.get("radius") is True,
            f"invalid location selector: {location}",
        )
        _assert(
            CONF_RADIUS_KM not in result["data_schema"].schema,
            "unexpected separate radius field",
        )
    limit = _schema_validator(result, CONF_RESULT_LIMIT)
    limit_config = getattr(limit, "config", None)
    _assert(
        limit_config is not None
        and _config_value(limit_config, "min") == 1
        and _config_value(limit_config, "max") == 100
        and _config_value(limit_config, "step") == 1,
        f"invalid result-limit selector: {limit_config}",
    )


def _schema_validator(result: dict[str, Any], field: str) -> Any:
    """Find a validator in a Home Assistant voluptuous schema."""
    for key, validator in result["data_schema"].schema.items():
        if getattr(key, "schema", key) == field:
            return validator
    raise AssertionError(f"Missing schema field: {field}")


def _selector_options(result: dict[str, Any]) -> list[str]:
    """Read station IDs from the actual SelectSelector returned by HA."""
    selector = _schema_validator(result, CONF_STATION_ID)
    config = getattr(selector, "config", None)
    options = _config_value(config, "options") or ()
    return [str(option["value"]) for option in options]


def _config_value(config: Any, key: str) -> Any:
    """Read selector config across Home Assistant's dict and object forms."""
    return config.get(key) if isinstance(config, dict) else getattr(config, key, None)


def _configured_station_ids(hass: HomeAssistant) -> set[str]:
    """Return station IDs from Home Assistant's live config-entry registry."""
    ids: set[str] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.data.get(CONF_STATION_ID) and not entry.data.get("_migrated_to_hub"):
            ids.add(str(entry.data[CONF_STATION_ID]))
        ids.update(
            str(subentry.data[CONF_STATION_ID])
            for subentry in getattr(entry, "subentries", {}).values()
            if subentry.subentry_type == "station" and subentry.data.get(CONF_STATION_ID)
        )
    return ids


async def _wait_for_station_states(
    hass: HomeAssistant,
    station_ids: list[str],
    timeout_seconds: int = 180,
) -> dict[str, int]:
    """Wait until every persisted station exposes a real state."""
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    registry = er.async_get(hass)
    while asyncio.get_running_loop().time() < deadline:
        summary: dict[str, int] = {}
        complete = True
        for station_id in station_ids:
            entity_ids = sorted(
                entity.entity_id
                for entity in registry.entities.values()
                if entity.platform == DOMAIN and str(entity.unique_id).startswith(f"{station_id}_")
            )
            states = [hass.states.get(entity_id) for entity_id in entity_ids]
            available = sum(
                state is not None and state.state not in {"unknown", "unavailable"}
                for state in states
            )
            summary[station_id] = available
            if not entity_ids or not available:
                complete = False
        if complete:
            return summary
        await asyncio.sleep(3)
    raise AssertionError(f"Stations did not expose live states: {summary}")


def _assert_v3_hub_and_entities(hass: HomeAssistant, configured_ids: list[str]) -> None:
    """Verify the v3 Hub, station subentries, and their registered entities."""
    entries = hass.config_entries.async_entries(DOMAIN)
    legacy_entries = [
        entry.entry_id
        for entry in entries
        if entry.version < 3 or entry.data.get("_migrated_to_hub")
    ]
    _assert(not legacy_entries, f"Legacy entries remain after migration: {legacy_entries}")
    active_entries = [entry for entry in entries if entry.state is ConfigEntryState.LOADED]
    _assert(len(active_entries) == 1, f"Expected one loaded entry, got {active_entries}")
    hub = active_entries[0]
    _assert(hub.version == 3 and hub.unique_id == "hub", f"Invalid v3 Hub entry: {hub}")
    station_ids = {
        str(subentry.data[CONF_STATION_ID])
        for subentry in hub.subentries.values()
        if subentry.subentry_type == "station"
    }
    _assert(station_ids == set(configured_ids), f"Unexpected Hub station subentries: {station_ids}")

    entities = [
        entity
        for entity in er.async_entries_for_config_entry(er.async_get(hass), hub.entry_id)
        if entity.platform == DOMAIN
    ]
    hub_entities = {
        (entity.domain, entity.unique_id): entity.entity_id
        for entity in entities
        if entity.config_subentry_id is None
    }
    for key in (
        ("sensor", "hub_csv_registry_last_update"),
        ("sensor", "hub_monitored_stations"),
        ("button", "hub_refresh_all_prices"),
        ("button", "hub_update_station_registry"),
    ):
        _assert(key in hub_entities, f"Missing Hub entity: {key}")
    monitored = hass.states.get(hub_entities["sensor", "hub_monitored_stations"])
    _assert(
        monitored is not None and monitored.state == str(len(configured_ids)),
        f"Expected Hub to monitor {len(configured_ids)} stations, got {monitored}",
    )
    event_ids = {entity.unique_id for entity in entities if entity.domain == "event"}
    missing_events = {f"{station_id}_price_changed" for station_id in configured_ids} - event_ids
    _assert(not missing_events, f"Missing station event entities: {missing_events}")
    for prefix in ("market_cheapest_", "market_average_"):
        _assert(
            any(domain == "sensor" and uid.startswith(prefix) for domain, uid in hub_entities),
            f"Missing Hub Market Summary sensor with prefix {prefix}",
        )


async def _exercise_services(hass: HomeAssistant, station_id: str) -> None:
    """Call real integration services and verify JSON responses/state refresh."""
    for service in (SERVICE_COMPARE_STATIONS, SERVICE_SEARCH_REGISTRY, SERVICE_REFRESH_PRICES):
        _assert(hass.services.has_service(DOMAIN, service), f"Missing service {service}")

    comparison: Any = await hass.services.async_call(
        DOMAIN,
        SERVICE_COMPARE_STATIONS,
        {},
        blocking=True,
        return_response=True,
    )
    _assert(isinstance(comparison, dict), f"Invalid comparison response: {comparison}")
    stations = comparison.get("stations", {})
    _assert(
        any(
            str(data.get("station_id")) == station_id
            for data in stations.values()
            if isinstance(data, dict)
        ),
        f"Station missing from comparison: {comparison}",
    )

    located_comparison = await hass.services.async_call(
        DOMAIN,
        SERVICE_COMPARE_STATIONS,
        {"quantity": 10, "location": ROME},
        blocking=True,
        return_response=True,
    )
    assert isinstance(located_comparison, dict), f"Invalid comparison: {located_comparison}"
    ranking = located_comparison.get("ranking")
    assert isinstance(ranking, list), f"Invalid comparison ranking: {ranking}"
    if ranking:
        _assert(
            all(isinstance(row, dict) and "estimated_total_eur" in row for row in ranking)
            and any(isinstance(row, dict) and "distance_km" in row for row in ranking),
            f"Comparison ranking missing estimated totals or distances: {ranking}",
        )

    hub = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, "hub")
    assert hub is not None, "Missing Hub config entry"
    hub_device = next(
        (
            device
            for device in dr.async_entries_for_config_entry(dr.async_get(hass), hub.entry_id)
            if (DOMAIN, "hub") in device.identifiers
        ),
        None,
    )
    assert hub_device is not None, "Missing Hub device"
    hub_comparison = await hass.services.async_call(
        DOMAIN,
        SERVICE_COMPARE_STATIONS,
        target={"device_id": hub_device.id},
        blocking=True,
        return_response=True,
    )
    assert isinstance(hub_comparison, dict), f"Invalid Hub comparison: {hub_comparison}"
    hub_stations = hub_comparison.get("stations")
    assert isinstance(hub_stations, dict), f"Invalid Hub comparison stations: {hub_stations}"
    hub_station_ids = {
        str(data.get("station_id")) for data in hub_stations.values() if isinstance(data, dict)
    }
    _assert(
        hub_station_ids == _configured_station_ids(hass),
        f"Hub comparison did not return all configured stations: {hub_station_ids}",
    )

    search: Any = await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH_REGISTRY,
        {CONF_MUNICIPALITY: "Roma", "limit": 1},
        blocking=True,
        return_response=True,
    )
    _assert(isinstance(search, dict), f"Invalid registry response: {search}")
    _assert(search.get("result_count", 0) <= 1, f"Registry limit failed: {search}")

    nearby_search = await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH_REGISTRY,
        {"location": ROME, "radius_km": 20, "limit": 1},
        blocking=True,
        return_response=True,
    )
    assert isinstance(nearby_search, dict), f"Invalid nearby registry response: {nearby_search}"
    results = nearby_search.get("results")
    _assert(
        nearby_search.get("result_count") == 1
        and isinstance(results, list)
        and len(results) == 1
        and isinstance(results[0], dict)
        and "distance_km" in results[0],
        f"Invalid nearby registry result: {nearby_search}",
    )

    refresh = await hass.services.async_call(
        DOMAIN,
        SERVICE_REFRESH_PRICES,
        {"station_ids": [station_id]},
        blocking=True,
        return_response=True,
    )
    _assert(
        isinstance(refresh, dict)
        and refresh.get("refreshed_station_ids") == [station_id]
        and refresh.get("refreshed_count") == 1,
        f"Invalid refresh response: {refresh}",
    )


async def _exercise_reload(hass: HomeAssistant, station_id: str) -> dict[str, Any]:
    """Reload one live entry and make sure its entities remain stable."""
    registry = er.async_get(hass)
    before = sorted(
        entity.entity_id
        for entity in registry.entities.values()
        if entity.platform == DOMAIN and str(entity.unique_id).startswith(f"{station_id}_")
    )
    entry = next(
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if str(entry.data.get(CONF_STATION_ID)) == station_id
        or any(
            str(subentry.data.get(CONF_STATION_ID)) == station_id
            for subentry in getattr(entry, "subentries", {}).values()
        )
    )
    station_ids = [
        str(subentry.data[CONF_STATION_ID])
        for subentry in getattr(entry, "subentries", {}).values()
        if subentry.subentry_type == "station" and subentry.data.get(CONF_STATION_ID)
    ]

    def hub_entity_ids() -> dict[tuple[str, str], str]:
        return {
            (entity.domain, entity.unique_id): entity.entity_id
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
            if entity.platform == DOMAIN
            and entity.config_subentry_id is None
            and entity.unique_id.startswith(("hub_", "market_"))
        }

    hub_before = hub_entity_ids()
    _assert(await hass.config_entries.async_reload(entry.entry_id), "Config entry reload failed")
    await _wait_for_station_states(hass, station_ids or [station_id])
    after = sorted(
        entity.entity_id
        for entity in registry.entities.values()
        if entity.platform == DOMAIN and str(entity.unique_id).startswith(f"{station_id}_")
    )
    _assert(before == after, f"Entity IDs changed after reload: {before} -> {after}")
    hub_after = hub_entity_ids()
    _assert(hub_before == hub_after, f"Hub entity IDs changed: {hub_before} -> {hub_after}")
    return {"station_id": station_id, "entity_count": len(after)}


async def _write_result(hass: HomeAssistant, result: dict[str, Any]) -> None:
    """Write probe output without blocking Home Assistant's event loop."""
    path = Path(hass.config.path("docker-probe-result.json"))
    payload = json.dumps(result, ensure_ascii=False, sort_keys=True)
    await hass.async_add_executor_job(path.write_text, payload, "utf-8")


def _assert(condition: bool, message: str) -> None:
    """Raise a compact assertion with useful probe context."""
    if not condition:
        raise AssertionError(message)
