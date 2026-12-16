from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast
from zlib import crc32

import homeassistant.helpers.config_validation as cv
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_platform, issue_registry
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_time_interval
from homeassistant.helpers.storage import STORAGE_DIR, Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CRON_EXPRESSION,
    CONF_MARKET_SUMMARY_ENABLED,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MIGRATED_TO_HUB,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    CSV_REGISTRY_STALE_ISSUE,
    CSV_UPDATE_INTERVAL,
    DEFAULT_CRON_EXPRESSION,
    DEFAULT_MARKET_SUMMARY_ENABLED,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    HUB_UNIQUE_ID,
    MARKET_SUMMARY_FUELS,
    SUBENTRY_TYPE_STATION,
)
from .coordinator import CarburantiDataUpdateCoordinator
from .cron_helper import CronSimError, get_next_run_time
from .csv_manager import get_shared_csv_manager
from .data_helpers import fuel_display_name, market_fuel_slug, normalize_service_mode
from .entity import hub_device_kwargs
from .runtime import (
    OsservaprezziConfigEntry,
    OsservaprezziRuntimeData,
    StationRuntimeData,
    get_domain_data,
)
from .services import async_register_services as _async_register_services

_LOGGER = logging.getLogger(__name__)
PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
]
CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)

RECENT_RESTORE_SKIP_REFRESH = timedelta(minutes=15)
INITIAL_REFRESH_RETRY_INTERVAL = timedelta(minutes=30)
STATION_NOT_FOUND_ISSUE = "station_not_found"

_LEGACY_DEFAULT_ENTITY_NAMES = frozenset(
    {
        "Address",
        "Brand",
        "Company",
        "Food & Beverage",
        "Workshop",
        "Camper/Truck Parking",
        "Camper Dump Station",
        "Children's Area",
        "Disabled Services",
        "Tire Service",
        "Car Wash",
        "EV Charging",
        "Food&Beverage",
        "Name",
        "Osservaprezzi ID",
        "Station ID",
        "Station Name",
        "Location",
        "Next Schedule Change",
        "Open",
        "Email",
        "Phone",
        "Website",
        "Servizi Disponibili",
        "Orari di Apertura",
        "Posizione Stazione",
    }
)

_LEGACY_REMOVED_ENTITY_UNIQUE_ID_SUFFIXES = frozenset(
    {
        "address",
        "nomeImpianto",
        "name",
        "id",
        "brand",
        "opening_hours",
        "services",
    }
)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up integration-level services."""
    _async_register_services(hass)
    return True


def _station_not_found_issue_id(subentry_id: str) -> str:
    """Return the repair issue ID for a station."""
    return f"{STATION_NOT_FOUND_ISSUE}_{subentry_id}"


def _async_create_station_not_found_issue(
    hass: HomeAssistant, entry: OsservaprezziConfigEntry, station: StationRuntimeData
) -> None:
    """Create a repair issue identifying the hub and station subentry."""
    subentry = entry.subentries.get(station.subentry_id)
    if subentry is None:
        return
    issue_registry.async_create_issue(
        hass,
        DOMAIN,
        _station_not_found_issue_id(station.subentry_id),
        is_fixable=True,
        data={"entry_id": entry.entry_id, "subentry_id": station.subentry_id},
        is_persistent=True,
        severity=issue_registry.IssueSeverity.ERROR,
        translation_key=STATION_NOT_FOUND_ISSUE,
        translation_placeholders={"station": subentry.title, "station_id": station.station_id},
    )


def _async_delete_station_not_found_issue(hass: HomeAssistant, subentry_id: str) -> None:
    """Remove a station repair issue."""
    issue_registry.async_delete_issue(hass, DOMAIN, _station_not_found_issue_id(subentry_id))


def _async_start_initial_refresh(
    hass: HomeAssistant,
    station: StationRuntimeData,
    entry: OsservaprezziConfigEntry,
    stop_event: asyncio.Event,
) -> asyncio.Task[None]:
    """Start the initial refresh loop for a config entry."""
    return entry.async_create_background_task(
        hass,
        _async_initial_refresh(hass, station, entry, stop_event),
        f"{DOMAIN}_{station.subentry_id}_initial_refresh",
    )


async def _async_initial_refresh(
    hass: HomeAssistant,
    station: StationRuntimeData,
    entry: OsservaprezziConfigEntry,
    stop_event: asyncio.Event,
) -> None:
    """Load the first station payload without blocking Home Assistant startup."""
    coordinator = station.coordinator
    while not stop_event.is_set():
        try:
            await coordinator.async_refresh()
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("Initial refresh failed for station %s", station.station_id)

        if coordinator.station_not_found:
            _async_create_station_not_found_issue(hass, entry, station)
            stop_event.set()
            return
        if getattr(coordinator, "last_update_success", False) and not getattr(
            coordinator, "last_refresh_from_cache", False
        ):
            _async_delete_station_not_found_issue(hass, station.subentry_id)
            stop_event.set()
            return

        try:
            await asyncio.wait_for(
                stop_event.wait(), INITIAL_REFRESH_RETRY_INTERVAL.total_seconds()
            )
        except TimeoutError:
            continue


async def _async_cancel_initial_refresh(task: asyncio.Task[None] | None) -> None:
    """Cancel and drain the initial refresh task during unload."""
    if task is None or task.done():
        return

    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _async_wait_for_task(task: asyncio.Task[None]) -> None:
    """Drain a task without letting repeated caller cancellation cancel it."""
    while True:
        try:
            await asyncio.shield(task)
            return
        except asyncio.CancelledError:
            if task.done():
                task.result()
                return


async def _async_release_stations(stations: dict[str, StationRuntimeData]) -> None:
    """Cancel callbacks and close each station coordinator."""
    released = list(stations.values())
    stations.clear()
    for station in released:
        if station.listener is not None:
            station.listener()
        if station.coordinator_listener is not None:
            station.coordinator_listener()
        await _async_cancel_initial_refresh(station.initial_refresh_task)
        await station.coordinator.async_shutdown()


async def async_setup_entry(hass: HomeAssistant, entry: OsservaprezziConfigEntry) -> bool:
    """Set up a hub and its station coordinators."""
    if entry.data.get(CONF_MIGRATED_TO_HUB):
        return True
    domain_data = get_domain_data(hass)
    csv_manager = get_shared_csv_manager(hass)
    if domain_data.csv_update_listener is None:

        async def _async_csv_update_callback(now: datetime) -> None:
            if not await csv_manager.async_periodic_update():
                _LOGGER.warning("Periodic CSV update failed")
                last_update = csv_manager.registry_status().get("last_update")
                updated = dt_util.parse_datetime(last_update) if last_update else None
                if updated is None or dt_util.now() - updated > timedelta(days=7):
                    issue_registry.async_create_issue(
                        hass,
                        DOMAIN,
                        CSV_REGISTRY_STALE_ISSUE,
                        is_fixable=False,
                        severity=issue_registry.IssueSeverity.WARNING,
                        translation_key=CSV_REGISTRY_STALE_ISSUE,
                    )
            else:
                issue_registry.async_delete_issue(hass, DOMAIN, CSV_REGISTRY_STALE_ISSUE)

        domain_data.csv_update_listener = async_track_time_interval(
            hass,
            _async_csv_update_callback,
            timedelta(hours=CSV_UPDATE_INTERVAL),
        )
    stations: dict[str, StationRuntimeData] = {}
    entry.runtime_data = OsservaprezziRuntimeData(stations=stations)
    station_subentries = [
        subentry
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_TYPE_STATION
    ]

    async def _setup_station(subentry: ConfigSubentry) -> None:
        station_options = {**entry.options, **subentry.data}
        coordinator = CarburantiDataUpdateCoordinator(hass, entry, subentry, csv_manager)
        station = StationRuntimeData(subentry.subentry_id, coordinator.station_id, coordinator)
        stations[subentry.subentry_id] = station
        await coordinator.async_restore()
        cron = station_options.get(CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION)
        stop_event = asyncio.Event()
        offset = timedelta(
            seconds=crc32(station.station_id.encode()) % 30 if len(station_subentries) > 1 else 0
        )

        def schedule() -> None:
            if subentry.subentry_id not in stations:
                return
            try:
                next_run = get_next_run_time(cron)
            except CronSimError, StopIteration, TypeError, ValueError:
                _LOGGER.warning(
                    "Invalid cron expression %r for station %s; using default %r",
                    cron,
                    station.station_id,
                    DEFAULT_CRON_EXPRESSION,
                )
                next_run = get_next_run_time(DEFAULT_CRON_EXPRESSION)
            scheduled_at = dt_util.as_utc(next_run) + offset
            station.next_scheduled_refresh = scheduled_at
            station.next_refresh = scheduled_at
            station.listener = async_track_point_in_utc_time(hass, refresh, scheduled_at)
            if station.schedule_listener is not None:
                station.schedule_listener()

        async def refresh(now: datetime) -> None:
            try:
                await coordinator.async_request_refresh()
            finally:
                schedule()

        @callback
        def refresh_result() -> None:
            if coordinator.station_not_found:
                _async_create_station_not_found_issue(hass, entry, station)
                stop_event.set()
            elif coordinator.last_update_success and not coordinator.last_refresh_from_cache:
                _async_delete_station_not_found_issue(hass, station.subentry_id)
                stop_event.set()

        schedule()
        station.coordinator_listener = coordinator.async_add_listener(refresh_result)
        restored_at = (
            dt_util.parse_datetime(coordinator.data["last_update"]) if coordinator.data else None
        )
        if restored_at is None or not (
            timedelta(0)
            <= dt_util.now() - dt_util.as_utc(restored_at)
            <= RECENT_RESTORE_SKIP_REFRESH
        ):
            station.initial_refresh_task = _async_start_initial_refresh(
                hass, station, entry, stop_event
            )

    platforms_loaded: list[Platform] = []
    try:
        await csv_manager.async_load_metadata()
        await _async_cleanup_orphaned_stations(hass)
        for subentry in station_subentries:
            await _setup_station(subentry)
        device_registry = dr.async_get(hass)
        hub_device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id, **hub_device_kwargs()
        )
        entry.runtime_data.hub_device_id = hub_device.id
        _async_cleanup_stale_registry(hass, entry, device_registry, hub_device.id)
        existing = {id(platform) for platform in entity_platform.async_get_platforms(hass, DOMAIN)}
        setup_task = hass.async_create_task(
            hass.config_entries.async_forward_entry_setups(entry, PLATFORMS),
            f"{DOMAIN}_{entry.entry_id}_platform_setup",
        )
        try:
            await asyncio.shield(setup_task)
        except BaseException:
            with contextlib.suppress(BaseException):
                await _async_wait_for_task(setup_task)
            platforms_loaded = [
                cast(Platform, platform.domain)
                for platform in entity_platform.async_get_platforms(hass, DOMAIN)
                if id(platform) not in existing and platform.config_entry is entry
            ]
            raise
    except BaseException:

        async def rollback() -> None:
            try:
                if platforms_loaded and not await hass.config_entries.async_unload_platforms(
                    entry, platforms_loaded
                ):
                    _LOGGER.error(
                        "Failed to unload platforms after setup failure for %s", entry.title
                    )
            finally:
                await _async_release_stations(stations)
                del entry.runtime_data
                _async_remove_csv_owner_if_unused(hass)

        cleanup_task = hass.async_create_task(rollback(), f"{DOMAIN}_{entry.entry_id}_rollback")
        try:
            await _async_wait_for_task(cleanup_task)
        except BaseException:
            _LOGGER.exception("Failed to roll back setup for %s", entry.title)
        raise
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def _async_cleanup_orphaned_stations(hass: HomeAssistant) -> None:
    """Remove station storage and repairs whose subentries no longer exist."""
    storage_dir = Path(hass.config.path(STORAGE_DIR))
    prefix = f"{DOMAIN}."
    suffix = ".data"
    paths = await hass.async_add_executor_job(lambda: list(storage_dir.glob(f"{prefix}*{suffix}")))
    entries = hass.config_entries.async_entries(DOMAIN)
    active_subentry_ids = {subentry_id for entry in entries for subentry_id in entry.subentries}
    # Legacy entries still own their original storage until migration finishes.
    owned_store_ids = active_subentry_ids | {entry.entry_id for entry in entries}
    for path in paths:
        if path.name[len(prefix) : -len(suffix)] not in owned_store_ids:
            await Store(hass, 1, path.name).async_remove()

    issue_prefix = f"{STATION_NOT_FOUND_ISSUE}_"
    for domain, issue_id in list(issue_registry.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(issue_prefix):
            subentry_id = issue_id.removeprefix(issue_prefix)
            if subentry_id not in active_subentry_ids:
                _async_delete_station_not_found_issue(hass, subentry_id)


def _async_cleanup_legacy_entity_registry(
    hass: HomeAssistant, entry: OsservaprezziConfigEntry, station_id: str
) -> None:
    """Remove retired entities and reset old default names during migration."""
    entity_registry = er.async_get(hass)
    prefix = f"{station_id}_"
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if not entity.unique_id.startswith(prefix):
            continue
        suffix = entity.unique_id.removeprefix(prefix)
        if entity.domain == "geo_location" or (
            entity.domain == "sensor"
            and (
                suffix in _LEGACY_REMOVED_ENTITY_UNIQUE_ID_SUFFIXES
                or suffix == "open_closed"
                or suffix.startswith("service_")
            )
        ):
            entity_registry.async_remove(entity.entity_id)
        elif entity.name in _LEGACY_DEFAULT_ENTITY_NAMES:
            entity_registry.async_update_entity(entity.entity_id, name=None)


def _async_cleanup_stale_registry(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    device_registry: dr.DeviceRegistry,
    hub_device_id: str,
) -> None:
    """Remove registry records for obsolete stations and excluded sensors."""
    station_ids = {
        subentry_id: str(subentry.data[CONF_STATION_ID])
        for subentry_id, subentry in entry.subentries.items()
        if subentry.subentry_type == SUBENTRY_TYPE_STATION
    }
    market_enabled = entry.options.get(CONF_MARKET_SUMMARY_ENABLED, DEFAULT_MARKET_SUMMARY_ENABLED)
    market_fuels = {
        slug
        for fuel in entry.options.get(CONF_MARKET_SUMMARY_FUELS, [])
        if (slug := market_fuel_slug(fuel))
    } or MARKET_SUMMARY_FUELS.keys()
    entity_registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        subentry_id = entity.config_subentry_id
        if subentry_id is None:
            if entity.domain == "sensor" and entity.unique_id.startswith(
                ("market_cheapest_", "market_average_")
            ):
                fuel = entity.unique_id.removeprefix("market_cheapest_").removeprefix(
                    "market_average_"
                )
                if not market_enabled or fuel not in market_fuels:
                    entity_registry.async_remove(entity.entity_id)
            continue

        station_id = station_ids.get(subentry_id)
        prefix = f"{station_id}_"
        if station_id is None or not entity.unique_id.startswith(prefix):
            entity_registry.async_remove(entity.entity_id)
            continue
        if entity.domain != "sensor":
            continue

        suffix = entity.unique_id.removeprefix(prefix)
        fuel, separator, mode = suffix.rpartition("_")
        if not separator or mode not in ("self", "servito"):
            continue
        station_options = {**entry.options, **entry.subentries[subentry_id].data}
        tracked_fuels = {
            cleaned.lower()
            for fuel in station_options.get(CONF_TRACKED_FUELS, [])
            if (cleaned := str(fuel).strip())
        }
        tracked_service_modes = {
            normalize_service_mode(mode)
            for mode in station_options.get(CONF_TRACKED_SERVICE_MODES, [])
        }
        if (
            tracked_fuels
            and fuel.lower() not in tracked_fuels
            and fuel_display_name(fuel).lower() not in tracked_fuels
        ) or (tracked_service_modes and normalize_service_mode(mode) not in tracked_service_modes):
            entity_registry.async_remove(entity.entity_id)

    expected_identifiers = {(DOMAIN, station_id) for station_id in station_ids.values()}
    expected_identifiers.add((DOMAIN, HUB_UNIQUE_ID))
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        identifiers: set[tuple[str, str]] = getattr(device, "identifiers", set())
        if identifiers & expected_identifiers:
            continue
        if (DOMAIN, "market_summary") in identifiers:
            _async_move_market_summary(entity_registry, device_registry, device.id, hub_device_id)
            continue
        if any(
            isinstance(item, tuple)
            and len(item) == 2
            and item[0] == DOMAIN
            and item[1] not in station_ids.values()
            for item in identifiers
        ):
            device_registry.async_remove_device(device.id)


def _async_move_market_summary(
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    market_device_id: str,
    hub_device_id: str,
) -> None:
    """Move registered sensors before removing their former device."""
    for entity in er.async_entries_for_device(
        entity_registry, market_device_id, include_disabled_entities=True
    ):
        entity_registry.async_update_entity(entity.entity_id, device_id=hub_device_id)
    device_registry.async_remove_device(market_device_id)


def _async_remove_csv_owner_if_unused(hass: HomeAssistant) -> None:
    """Remove registry-wide resources when no config entries remain."""
    if any(
        getattr(entry, "runtime_data", None) is not None
        for entry in hass.config_entries.async_entries(DOMAIN)
    ):
        return

    domain_data = get_domain_data(hass)
    listener = domain_data.csv_update_listener
    domain_data.csv_update_listener = None
    if listener is not None:
        listener()
    csv_manager = domain_data.csv_manager
    domain_data.csv_manager = None
    if csv_manager is not None:
        csv_manager.async_close()


async def async_migrate_entry(hass: HomeAssistant, config_entry: OsservaprezziConfigEntry) -> bool:
    """Migrate older config entries to the current schema."""
    _LOGGER.debug("Migrating config entry from version %s", config_entry.version)

    if config_entry.version not in (1, 2):
        return True

    raw_station_id = config_entry.data.get(CONF_STATION_ID)
    station_id = (
        ""
        if raw_station_id is None or isinstance(raw_station_id, bool)
        else str(raw_station_id).strip()
    )
    if not station_id:
        _LOGGER.error(
            "Legacy config entry %s has no valid station ID and cannot be migrated automatically",
            config_entry.entry_id,
        )
        return False

    if config_entry.version == 1:
        _async_migrate_v1_to_v2(hass, config_entry)
    await _async_migrate_v2_to_v3(hass, config_entry, station_id)
    return True


def _async_migrate_v1_to_v2(hass: HomeAssistant, config_entry: OsservaprezziConfigEntry) -> None:
    """Convert the legacy update time to a cron expression."""
    new_data = config_entry.data.copy()
    new_options = config_entry.options.copy()
    new_data.pop("config_type", None)
    if "update_time" in new_options or "update_time" in new_data:
        data_update_time = new_data.pop("update_time", None)
        update_time = new_options.pop("update_time", data_update_time)
        if CONF_CRON_EXPRESSION not in new_options and CONF_CRON_EXPRESSION not in new_data:
            match = (
                re.fullmatch(
                    r"([01]?[0-9]|2[0-3]):([0-5][0-9])(?::[0-5][0-9])?",
                    update_time.strip(),
                )
                if isinstance(update_time, str)
                else None
            )
            if match:
                hour, minute = map(int, match.groups())
                new_options[CONF_CRON_EXPRESSION] = f"{minute} {hour} * * *"
            else:
                _LOGGER.warning("Ignoring invalid legacy update_time: %r", update_time)

    hass.config_entries.async_update_entry(
        config_entry, data=new_data, options=new_options, version=2
    )


def _legacy_station_subentry_data(
    config_entry: OsservaprezziConfigEntry, station_id: str
) -> dict[str, Any]:
    """Carry over explicit station settings, giving legacy options precedence."""
    station_data: dict[str, Any] = {CONF_STATION_ID: station_id}
    for key in (
        CONF_CRON_EXPRESSION,
        CONF_PRICE_STALE_HOURS,
        CONF_TRACKED_FUELS,
        CONF_TRACKED_SERVICE_MODES,
    ):
        if key in config_entry.options:
            station_data[key] = config_entry.options[key]
        elif key in config_entry.data:
            station_data[key] = config_entry.data[key]
    if CONF_TRACKED_SERVICE_MODES in station_data:
        station_data[CONF_TRACKED_SERVICE_MODES] = [
            normalize_service_mode(mode) for mode in station_data[CONF_TRACKED_SERVICE_MODES]
        ]
    for key, default in (
        (CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION),
        (CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS),
        (CONF_TRACKED_FUELS, []),
        (CONF_TRACKED_SERVICE_MODES, []),
    ):
        if station_data.get(key) == default:
            del station_data[key]
    return station_data


async def _async_migrate_v2_to_v3(
    hass: HomeAssistant, config_entry: OsservaprezziConfigEntry, station_id: str
) -> None:
    """Move the legacy station into a Hub subentry."""
    _async_cleanup_legacy_entity_registry(hass, config_entry, station_id)
    station_title = config_entry.title
    station_data = _legacy_station_subentry_data(config_entry, station_id)

    hub = next(
        (
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.entry_id != config_entry.entry_id and entry.unique_id == HUB_UNIQUE_ID
        ),
        None,
    )
    first_entry = hub is None
    if hub is None:
        hub = config_entry
        hass.config_entries.async_update_entry(
            hub,
            version=3,
            unique_id=HUB_UNIQUE_ID,
            title="Osservaprezzi Carburanti",
            data={},
            options={},
        )
    subentry = next(
        (
            item
            for item in hub.subentries.values()
            if item.subentry_type == SUBENTRY_TYPE_STATION and item.unique_id == station_id
        ),
        None,
    )
    if subentry is None:
        subentry = ConfigSubentry(
            data=MappingProxyType(station_data),
            subentry_type=SUBENTRY_TYPE_STATION,
            title=station_title,
            unique_id=station_id,
        )
        hass.config_entries.async_add_subentry(hub, subentry)

    _async_migrate_station_registries(hass, config_entry, station_id, hub, subentry, first_entry)
    await _async_migrate_station_cache(hass, config_entry, station_id, subentry)

    if not first_entry:
        hass.config_entries.async_update_entry(
            config_entry,
            version=3,
            data={CONF_MIGRATED_TO_HUB: True},
            options={},
            unique_id=None,
        )
        if getattr(hub, "state", None) not in (None, ConfigEntryState.NOT_LOADED):
            hass.config_entries.async_schedule_reload(hub.entry_id)
        hass.async_create_task(hass.config_entries.async_remove(config_entry.entry_id))


def _async_migrate_station_registries(
    hass: HomeAssistant,
    config_entry: OsservaprezziConfigEntry,
    station_id: str,
    hub: OsservaprezziConfigEntry,
    subentry: ConfigSubentry,
    first_entry: bool,
) -> None:
    """Reassign station and Market Summary entities and devices to the Hub."""
    entity_registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entity_registry, config_entry.entry_id):
        if entity.unique_id.startswith(("market_cheapest_", "market_average_")):
            if not first_entry:
                entity_registry.async_update_entity(
                    entity.entity_id,
                    config_entry_id=hub.entry_id,
                    config_subentry_id=None,
                )
            continue
        entity_registry.async_update_entity(
            entity.entity_id,
            config_entry_id=hub.entry_id,
            config_subentry_id=subentry.subentry_id,
        )
    device_registry = dr.async_get(hass)
    entry_devices = dr.async_entries_for_config_entry(device_registry, config_entry.entry_id)
    device = next(
        (item for item in entry_devices if (DOMAIN, station_id) in item.identifiers),
        None,
    )
    if device is not None:
        update_device = device_registry.async_update_device
        if "new_config_entry_id" in inspect.signature(update_device).parameters:
            update_device(
                device.id,
                new_config_entry_id=hub.entry_id,
                new_config_subentry_id=subentry.subentry_id,
            )
        else:
            # Legacy registries remove from the original subentries of each call.
            update_device(
                device.id,
                add_config_entry_id=hub.entry_id,
                add_config_subentry_id=subentry.subentry_id,
            )
            update_device(
                device.id,
                remove_config_entry_id=config_entry.entry_id,
                remove_config_subentry_id=None,
            )
    market_device = next(
        (item for item in entry_devices if (DOMAIN, "market_summary") in item.identifiers),
        None,
    )
    if market_device is not None:
        hub_device = device_registry.async_get_or_create(
            config_entry_id=hub.entry_id, **hub_device_kwargs()
        )
        _async_move_market_summary(
            entity_registry, device_registry, market_device.id, hub_device.id
        )


async def _async_migrate_station_cache(
    hass: HomeAssistant,
    config_entry: OsservaprezziConfigEntry,
    station_id: str,
    subentry: ConfigSubentry,
) -> None:
    """Transfer the legacy payload to subentry storage when needed."""
    old_store: Store[Any] = Store(hass, 1, f"{DOMAIN}.{config_entry.entry_id}.data")
    station_store: Store[Any] = Store(hass, 1, f"{DOMAIN}.{subentry.subentry_id}.data")
    try:
        old_cache = await old_store.async_load()
        if old_cache is not None:
            if await station_store.async_load() is None:
                await station_store.async_save(old_cache)
                # Store.async_save logs write failures without raising.
                if await station_store.async_load() is None:
                    raise OSError("Migrated station cache could not be read")
            await old_store.async_remove()
    except Exception:
        _LOGGER.exception("Could not migrate cached payload for station %s", station_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: OsservaprezziConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removal of devices that no longer represent configured stations."""
    protected_identifiers = {
        (DOMAIN, str(subentry.data[CONF_STATION_ID]))
        for subentry in config_entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_TYPE_STATION
    }
    protected_identifiers.add((DOMAIN, HUB_UNIQUE_ID))
    return device_entry.identifiers.isdisjoint(protected_identifiers)


async def async_unload_entry(hass: HomeAssistant, entry: OsservaprezziConfigEntry) -> bool:
    """Unload the hub and its station resources."""
    if entry.data.get(CONF_MIGRATED_TO_HUB):
        return True
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    stations = entry.runtime_data.stations
    await _async_release_stations(stations)
    del entry.runtime_data
    _async_remove_csv_owner_if_unused(hass)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: OsservaprezziConfigEntry) -> None:
    """Remove repair issues and persisted storage owned by a deleted config entry."""
    for subentry in entry.subentries.values():
        _async_delete_station_not_found_issue(hass, subentry.subentry_id)
        await Store(hass, 1, f"{DOMAIN}.{subentry.subentry_id}.data").async_remove()
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.data").async_remove()


async def async_reload_entry(hass: HomeAssistant, entry: OsservaprezziConfigEntry) -> None:
    """Reload a config entry when options change."""
    _LOGGER.info("Reloading entry %s to apply updated settings", entry.title)
    await hass.config_entries.async_reload(entry.entry_id)
