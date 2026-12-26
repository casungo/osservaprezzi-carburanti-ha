from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import homeassistant.helpers.config_validation as cv
from homeassistant.config_entries import ConfigEntryState as ConfigEntryState
from homeassistant.config_entries import ConfigSubentry as ConfigSubentry  # noqa: TC002
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_platform, issue_registry
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_time_interval
from homeassistant.helpers.storage import STORAGE_DIR, Store
from homeassistant.util import dt as dt_util

from .const import (
    API_REQUEST_INTERVAL_SECONDS,
    CONF_MARKET_SUMMARY_ENABLED,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MIGRATED_TO_HUB,
    CONF_STATION_ID,
    CSV_REGISTRY_STALE_ISSUE,
    CSV_UPDATE_INTERVAL,
    DEFAULT_CRON_EXPRESSION,
    DEFAULT_MARKET_SUMMARY_ENABLED,
    DOMAIN,
    HUB_UNIQUE_ID,
    LEGACY_MARKET_SUMMARY_DEVICE_ID,
    LEGACY_SERVICE_MODE_SERVED,
    MARKET_SUMMARY_FUELS,
    SUBENTRY_TYPE_STATION,
    ServiceMode,
)
from .const import CONF_CRON_EXPRESSION as CONF_CRON_EXPRESSION
from .const import CONF_PRICE_STALE_HOURS as CONF_PRICE_STALE_HOURS
from .const import CONF_TRACKED_FUELS as CONF_TRACKED_FUELS
from .const import CONF_TRACKED_SERVICE_MODES as CONF_TRACKED_SERVICE_MODES
from .const import DEFAULT_PRICE_STALE_HOURS as DEFAULT_PRICE_STALE_HOURS
from .coordinator import CarburantiDataUpdateCoordinator
from .cron_helper import CronSimError, get_next_run_time
from .csv_manager import CSVStationManager, get_shared_csv_manager
from .data_helpers import (
    is_fuel_tracked,
    market_fuel_slug,
    parse_fuel_key,
)
from .entity import hub_device_kwargs
from .migrations import (
    _LEGACY_REMOVED_ENTITY_UNIQUE_ID_SUFFIXES as _LEGACY_REMOVED_ENTITY_UNIQUE_ID_SUFFIXES,
)
from .migrations import (
    _async_cleanup_legacy_entity_registry as _async_cleanup_legacy_entity_registry,
)
from .migrations import _async_move_market_summary
from .migrations import async_migrate_entry as _async_migrate_entry
from .options_helpers import effective_station_options
from .runtime import (
    OsservaprezziConfigEntry,
    OsservaprezziRuntimeData,
    StationRuntimeData,
    get_domain_data,
)
from .services import async_register_services as _async_register_services

_DEFAULT_GET_NEXT_RUN_TIME = get_next_run_time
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
            station.listener = None
        if station.coordinator_listener is not None:
            station.coordinator_listener()
            station.coordinator_listener = None
        station.schedule_listener = None
        await _async_cancel_initial_refresh(station.initial_refresh_task)
        station.initial_refresh_task = None
        await station.coordinator.async_shutdown()


async def _async_setup_station(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    subentry: ConfigSubentry,
    csv_manager: CSVStationManager,
    *,
    apply_jitter: bool = False,
    station_index: int = 0,
    coordinator: CarburantiDataUpdateCoordinator | None = None,
) -> None:
    """Restore a station and start its refresh schedule."""
    stations = entry.runtime_data.stations
    station_options = effective_station_options(entry, subentry)
    if coordinator is None:
        coordinator = CarburantiDataUpdateCoordinator(hass, entry, subentry, csv_manager)
        await coordinator.async_restore()
    station = StationRuntimeData(subentry.subentry_id, coordinator.station_id, coordinator)
    stations[subentry.subentry_id] = station
    cron = station_options.cron_expression
    stop_event = asyncio.Event()
    offset = timedelta(seconds=station_index * API_REQUEST_INTERVAL_SECONDS if apply_jitter else 0)

    def _compute_next_run(expr: str, base_time: datetime | None) -> datetime:
        if base_time is not None and get_next_run_time is _DEFAULT_GET_NEXT_RUN_TIME:
            return get_next_run_time(expr, base_time)
        return get_next_run_time(expr)

    def schedule(base_time: datetime | None = None) -> None:
        if subentry.subentry_id not in stations:
            return
        try:
            next_run = _compute_next_run(cron, base_time)
        except CronSimError, StopIteration, TypeError, ValueError:
            _LOGGER.warning(
                "Invalid cron expression %r for station %s; using default %r",
                cron,
                station.station_id,
                DEFAULT_CRON_EXPRESSION,
            )
            next_run = _compute_next_run(DEFAULT_CRON_EXPRESSION, base_time)
        scheduled_at = dt_util.as_utc(next_run) + offset
        station.next_scheduled_refresh = scheduled_at
        station.next_refresh = scheduled_at
        station.listener = async_track_point_in_utc_time(hass, refresh, scheduled_at)
        if station.schedule_listener is not None:
            station.schedule_listener()

    async def refresh(now: datetime) -> None:
        previous_target = station.next_scheduled_refresh
        try:
            await coordinator.async_request_refresh()
        finally:
            current = dt_util.now()
            anchor = (
                max(current, dt_util.as_local(previous_target))
                if previous_target is not None
                else current
            )
            schedule(anchor + timedelta(seconds=1))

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
        timedelta(0) <= dt_util.now() - dt_util.as_utc(restored_at) <= RECENT_RESTORE_SKIP_REFRESH
    ):
        station.initial_refresh_task = _async_start_initial_refresh(
            hass, station, entry, stop_event
        )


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
    platforms_loaded: list[Platform] = []
    try:
        await csv_manager.async_load_metadata()
        await _async_cleanup_orphaned_stations(hass)
        for subentry in station_subentries:
            coordinator = CarburantiDataUpdateCoordinator(hass, entry, subentry, csv_manager)
            stations[subentry.subentry_id] = StationRuntimeData(
                subentry.subentry_id, coordinator.station_id, coordinator
            )
        if stations:
            await asyncio.gather(
                *(station.coordinator.async_restore() for station in stations.values())
            )
        for index, subentry in enumerate(station_subentries):
            await _async_setup_station(
                hass,
                entry,
                subentry,
                csv_manager,
                apply_jitter=len(station_subentries) > 1,
                station_index=index,
                coordinator=stations[subentry.subentry_id].coordinator,
            )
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
                cast("Platform", platform.domain)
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
        fuel, mode = parse_fuel_key(suffix)
        if mode not in (ServiceMode.SELF, ServiceMode.SERVED):
            continue
        # Only legacy price entity suffixes belong to this cleanup.
        if not suffix.endswith(("_self", f"_{LEGACY_SERVICE_MODE_SERVED}")):
            continue
        station_options = effective_station_options(entry, entry.subentries[subentry_id])
        tracked_fuels, tracked_service_modes = station_options.fuel_filters()
        if not is_fuel_tracked(fuel, mode, tracked_fuels, tracked_service_modes):
            entity_registry.async_remove(entity.entity_id)

    expected_identifiers = {(DOMAIN, station_id) for station_id in station_ids.values()}
    expected_identifiers.add((DOMAIN, HUB_UNIQUE_ID))
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        identifiers: set[tuple[str, str]] = getattr(device, "identifiers", set())
        if identifiers & expected_identifiers:
            continue
        if (DOMAIN, LEGACY_MARKET_SUMMARY_DEVICE_ID) in identifiers:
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
    return await _async_migrate_entry(hass, config_entry, store=Store)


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
