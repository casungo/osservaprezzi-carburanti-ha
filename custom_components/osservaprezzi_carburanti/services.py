"""Integration-wide actions for station prices and registry maintenance."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timedelta
from functools import partial
from statistics import mean
from typing import TYPE_CHECKING, Any, cast

import aiohttp
import voluptuous as vol

import homeassistant.helpers.config_validation as cv
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.target import (
    SelectedEntities,
    TargetSelection,
    async_extract_referenced_entity_ids,
)
from homeassistant.util import dt as dt_util

from .api import INTERACTIVE_MAX_WAIT_SECONDS, api_backoff_remaining_seconds, fetch_station_data
from .const import (
    CONF_DEFAULT_CONSUMPTION,
    CONF_DEFAULT_REFUEL_QUANTITY,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CSV_REGISTRY_STALE_ISSUE,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    HUB_UNIQUE_ID,
    SERVICE_CLEAR_CACHE,
    SERVICE_CLEAR_STATION_CACHE,
    SERVICE_COMPARE_STATIONS,
    SERVICE_FORCE_CSV_UPDATE,
    SERVICE_GET_PRICE_HISTORY,
    SERVICE_PREVIEW_STATION,
    SERVICE_REFRESH_PRICES,
    SERVICE_SEARCH_REGISTRY,
    STATION_SERVICES,
    SUBENTRY_TYPE_STATION,
    ScheduleChangeType,
    ServiceMode,
)
from .coordinator import CarburantiDataUpdateCoordinator  # noqa: TC001
from .csv_manager import RegistryUnavailableError, get_shared_csv_manager
from .data_helpers import (
    as_coordinate,
    fuel_display_name,
    fuel_family,
    fuel_unit,
    matches_fuel_family,
    osservaprezzi_url,
    parse_coordinate,
    station_display_name,
)
from .discovery import (
    brand_matches,
    find_nearby_stations,
    find_nearby_stations_with_count,
    find_stations_by_area,
    find_stations_by_area_with_count,
    haversine_distance_km,
    normalized_brands,
    station_type_matches,
)
from .entity import _get_available_service_ids
from .price_metadata import (
    finite_price,
    parse_price_update,
    price_history_metadata,
    price_metadata,
)
from .runtime import get_domain_data
from .schedule import (
    compute_next_change,
    has_valid_opening_hours,
    is_self_service_h24_for_date,
    is_station_open,
    station_holidays,
)

if TYPE_CHECKING:
    from homeassistant.helpers.typing import VolSchemaType

    from .models import ProcessedPayload, ProcessedStationInfo

_DEFAULT_FIND_NEARBY_STATIONS = find_nearby_stations
_DEFAULT_FIND_STATIONS_BY_AREA = find_stations_by_area
_LOGGER = logging.getLogger(__name__)

_STATION_TARGET_KEYS = ("area_id", "device_id", "entity_id", "floor_id", "label_id")
_STATION_TARGET_FIELDS = {
    **{
        vol.Optional(key): vol.Any("none", vol.All(cv.ensure_list, [cv.string]))
        for key in _STATION_TARGET_KEYS
        if key != "entity_id"
    },
    vol.Optional("entity_id"): vol.Any("all", "none", vol.All(cv.ensure_list, [cv.string])),
    vol.Optional("exclude"): vol.Schema(
        {vol.Optional(key): vol.All(cv.ensure_list, [cv.string]) for key in _STATION_TARGET_KEYS}
    ),
}


def _require_origin_coordinates(location: object) -> tuple[float, float]:
    """Read a complete pair of valid coordinates."""
    if isinstance(location, Mapping):
        latitude = parse_coordinate(location.get("latitude"), -90, 90)
        longitude = parse_coordinate(location.get("longitude"), -180, 180)
        if latitude is not None and longitude is not None:
            return latitude, longitude
    raise ServiceValidationError(
        "Both latitude and longitude are required",
        translation_domain=DOMAIN,
        translation_key="missing_coordinates",
    )


def _validate_location(location: Any) -> Any:
    """Validate a location selector value without using its radius."""
    _require_origin_coordinates(location)
    return location


_STATION_IDS = vol.All(cv.ensure_list, [cv.string])
_CLEAR_STATION_CACHE_SCHEMA = vol.Schema(
    {vol.Required("station_ids"): vol.All(_STATION_IDS, vol.Length(min=1))}
)


def _comparison_limit(value: object) -> int:
    """Accept whole numbers from YAML and the number selector."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 100:
        raise vol.Invalid("expected an integer between 1 and 100")
    limit = int(value)
    if limit != value:
        raise vol.Invalid("expected an integer between 1 and 100")
    return limit


def _nonnegative_number(value: object) -> float:
    number = finite_price(value)
    if number is None or number < 0:
        raise vol.Invalid("expected a finite nonnegative number")
    return number


_ORIGIN_DOMAINS = {"zone", "person", "device_tracker"}


def _validate_origin_entity(value: Any) -> str:
    entity_id = cv.entity_id(value)
    if entity_id.partition(".")[0] not in _ORIGIN_DOMAINS:
        raise vol.Invalid("expected a zone, person or device tracker")
    return entity_id


_SORT_FIELDS = {
    "distance": "distance_km",
    "net_cost": "net_total_eur",
    "vs_avg_30d": "vs_avg_30d_pct",
    "freshness": "last_update",
}
_FUEL_FIELDS = {
    vol.Optional("fuel_type", default=""): str,
    vol.Optional("service_mode", default=ServiceMode.ANY): vol.In(list(ServiceMode)),
}
_BRAND_FIELDS = {
    vol.Optional("brands"): vol.All(cv.ensure_list, [cv.string]),
    vol.Optional("exclude_brands"): vol.All(cv.ensure_list, [cv.string]),
}
_COMPARE_STATIONS_SCHEMA = vol.Schema(
    {
        **_STATION_TARGET_FIELDS,
        **_FUEL_FIELDS,
        **_BRAND_FIELDS,
        vol.Optional("station_ids"): _STATION_IDS,
        vol.Optional("limit"): _comparison_limit,
        vol.Optional("fuel_family"): vol.In(("petrol", "diesel", "lpg", "methane")),
        vol.Optional("station_type"): str,
        vol.Optional("required_services"): vol.All(cv.ensure_list, [vol.In(STATION_SERVICES)]),
        vol.Optional("exclude_suspect", default=False): bool,
        vol.Optional("exclude_stale", default=False): bool,
        vol.Optional("only_open", default=False): bool,
        vol.Optional("quantity"): vol.All(vol.Coerce(float), _nonnegative_number),
        vol.Optional("consumption_per_100km"): vol.All(vol.Coerce(float), _nonnegative_number),
        vol.Optional("round_trip", default=True): bool,
        vol.Optional("use_vehicle_profile", default=False): bool,
        vol.Optional("open_for_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=10080)),
        vol.Optional("sort_by", default="price"): vol.In(["price", *_SORT_FIELDS]),
        vol.Optional("zone"): cv.entity_id,
        vol.Optional("origin_entity"): _validate_origin_entity,
        vol.Optional("location"): _validate_location,
    }
)
_REFRESH_PRICES_SCHEMA = vol.Schema(
    {
        vol.Optional("station_ids"): _STATION_IDS,
        vol.Optional("continue_on_error", default=False): bool,
        **_STATION_TARGET_FIELDS,
    }
)
_GET_PRICE_HISTORY_SCHEMA = _REFRESH_PRICES_SCHEMA.extend(_FUEL_FIELDS)
_PREVIEW_STATION_SCHEMA = vol.Schema({vol.Required("station_id"): cv.string})
_SEARCH_REGISTRY_SCHEMA = vol.Schema(
    {
        **_BRAND_FIELDS,
        vol.Optional("origin"): _validate_location,
        vol.Optional("destination"): _validate_location,
        vol.Optional("corridor_width_km"): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=200)),
        vol.Optional("radius_km"): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=200, min_included=False)
        ),
        vol.Optional("zone"): cv.entity_id,
        vol.Optional("origin_entity"): _validate_origin_entity,
        vol.Optional("location"): _validate_location,
        vol.Optional("query", default=""): str,
        vol.Optional("municipality", default=""): str,
        vol.Optional("province", default=""): str,
        vol.Optional("station_type", default=""): str,
        vol.Optional("exclude_configured", default=False): bool,
        vol.Optional("limit", default=20): vol.All(
            vol.Coerce(int),
            vol.Range(min=1, max=50),
        ),
    }
)


def _resolve_origin_coordinates(
    hass: HomeAssistant, data: dict[str, Any]
) -> tuple[float, float] | None:
    """Resolve an optional origin from an entity or a location selector."""
    if entity_id := data.get("origin_entity"):
        state = hass.states.get(entity_id)
        if state is None:
            raise ServiceValidationError(
                "Origin entity not found",
                translation_domain=DOMAIN,
                translation_key="origin_entity_not_found",
            )
        return _require_origin_coordinates(state.attributes)
    if zone := data.get("zone"):
        state = hass.states.get(zone)
        if state is None:
            raise ServiceValidationError(
                "Zone not found", translation_domain=DOMAIN, translation_key="zone_not_found"
            )
        return _require_origin_coordinates(state.attributes)
    if location := data.get("origin", data.get("location")):
        return _require_origin_coordinates(location)
    return None


_REFRESH_CONCURRENCY = 4


async def _refresh_one_coordinator(
    hass: HomeAssistant,
    entry_id: str,
    coordinator: CarburantiDataUpdateCoordinator,
    action: str,
    semaphore: asyncio.Semaphore,
) -> str | None:
    """Refresh one station under bounded concurrency, returning its ID on failure."""
    async with semaphore:
        if api_backoff_remaining_seconds(hass) > INTERACTIVE_MAX_WAIT_SECONDS:
            _LOGGER.warning(
                "Skipped station %s refresh during API backoff after %s",
                coordinator.station_id,
                action,
            )
            return coordinator.station_id
        try:
            await coordinator.async_request_manual_refresh()
        except Exception:
            _LOGGER.exception("Station refresh failed for entry %s after %s", entry_id, action)
            return coordinator.station_id
        if not coordinator.last_update_success or coordinator.last_refresh_from_cache:
            _LOGGER.warning(
                "Station refresh did not retrieve prices for entry %s after %s",
                entry_id,
                action,
            )
            return coordinator.station_id
        _LOGGER.info("%s completed for entry %s", action, entry_id)
        return None


async def async_refresh_coordinators(
    hass: HomeAssistant,
    coordinators: list[tuple[str, CarburantiDataUpdateCoordinator]],
    action: str,
    *,
    continue_on_error: bool = False,
) -> list[str]:
    """Refresh each coordinator and return failed station IDs when requested."""
    semaphore = asyncio.Semaphore(_REFRESH_CONCURRENCY)
    results = await asyncio.gather(
        *(
            _refresh_one_coordinator(hass, entry_id, coordinator, action, semaphore)
            for entry_id, coordinator in coordinators
        )
    )
    failed_station_ids = [station_id for station_id in results if station_id is not None]

    if failed_station_ids and not continue_on_error:
        raise HomeAssistantError(
            f"{len(failed_station_ids)} station refresh(es) failed after {action}",
            translation_domain=DOMAIN,
            translation_key="station_refresh_failed",
            translation_placeholders={"count": str(len(failed_station_ids))},
        )
    return failed_station_ids


def _iter_coordinators(hass: HomeAssistant) -> list[tuple[str, CarburantiDataUpdateCoordinator]]:
    """Return the coordinators for loaded station subentries."""
    coordinators: list[tuple[str, CarburantiDataUpdateCoordinator]] = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        for subentry_id, station in runtime.stations.items():
            coordinators.append((subentry_id, station.coordinator))
    return coordinators


def _station_targets(
    hass: HomeAssistant,
    selected: SelectedEntities,
) -> tuple[set[str], set[str], set[str | None]]:
    """Map resolved Home Assistant references to stations and Hubs."""
    station_ids: set[str] = set()
    subentry_ids: set[str] = set()
    hub_entry_ids: set[str | None] = set()
    devices = dr.async_get(hass)
    for device_id in selected.referenced_devices:
        if (device := devices.async_get(device_id)) is not None:
            if (DOMAIN, HUB_UNIQUE_ID) in device.identifiers:
                config_entry_id: str | None = getattr(device, "config_entry_id", None)
                if config_entry_id is None:
                    hub_entry_ids.update(device.config_entries)
                else:
                    hub_entry_ids.add(config_entry_id)
            station_ids.update(
                identifier
                for domain, identifier in device.identifiers
                if domain == DOMAIN and identifier not in {HUB_UNIQUE_ID, "market_summary"}
            )
    entities = er.async_get(hass)
    for entity_id in selected.referenced | selected.indirectly_referenced:
        entity = entities.async_get(entity_id)
        if entity is not None and entity.platform == DOMAIN:
            if entity.config_subentry_id is None:
                hub_entry_ids.add(entity.config_entry_id)
            else:
                subentry_ids.add(entity.config_subentry_id)
    return station_ids, subentry_ids, hub_entry_ids


def _targeted_coordinators(
    hass: HomeAssistant,
    call: ServiceCall,
) -> list[tuple[str, CarburantiDataUpdateCoordinator]]:
    """Select loaded stations by Home Assistant target or explicit station ID."""
    data = call.data
    has_target = any(key in data for key in _STATION_TARGET_KEYS)
    all_stations = data.get("entity_id") == "all" or (not has_target and "station_ids" not in data)
    station_ids: set[str] = set()
    subentry_ids: set[str] = set()
    hub_entry_ids: set[str | None] = set()
    if has_target:
        selected = async_extract_referenced_entity_ids(hass, TargetSelection(data))
        station_ids, subentry_ids, hub_entry_ids = _station_targets(hass, selected)
    station_ids.update(
        station_id.strip() for station_id in data.get("station_ids", []) if station_id.strip()
    )

    excluded_stations: set[str] = set()
    excluded_subentries: set[str] = set()
    if exclude := data.get("exclude"):
        # Translate exclusions to stations as well, including stations selected via the Hub.
        excluded = async_extract_referenced_entity_ids(
            hass, TargetSelection(exclude), primary_entities_only=False
        )
        excluded_stations, excluded_subentries, _ = _station_targets(hass, excluded)

    return [
        (subentry_id, coordinator)
        for subentry_id, coordinator in _iter_coordinators(hass)
        if (
            all_stations
            or subentry_id in subentry_ids
            or coordinator.station_id in station_ids
            or (hub_entry_ids and coordinator.config_entry.entry_id in hub_entry_ids)
        )
        and subentry_id not in excluded_subentries
        and (not excluded_stations or coordinator.station_id not in excluded_stations)
    ]


async def _handle_force_csv_update(hass: HomeAssistant, call: ServiceCall) -> None:
    _LOGGER.info("Service force_csv_update triggered")
    coordinators = _iter_coordinators(hass)
    entry_id, primary_coordinator = coordinators[0] if coordinators else ("shared", None)
    try:
        success = (
            await primary_coordinator.async_force_csv_update()
            if primary_coordinator
            else await get_shared_csv_manager(hass).async_update_csv_data(force_update=True)
        )
    except Exception as err:
        _LOGGER.exception("CSV update failed for entry %s", entry_id)
        raise HomeAssistantError(
            "Unable to update the station cache",
            translation_domain=DOMAIN,
            translation_key="cache_update_failed",
        ) from err
    if not success:
        _LOGGER.warning("CSV update failed for entry %s", entry_id)
        raise HomeAssistantError(
            "Unable to update the station cache",
            translation_domain=DOMAIN,
            translation_key="cache_update_failed",
        )

    issue_registry.async_delete_issue(hass, DOMAIN, CSV_REGISTRY_STALE_ISSUE)
    await async_refresh_coordinators(hass, coordinators, "CSV update")


async def _handle_clear_cache(hass: HomeAssistant, call: ServiceCall) -> None:
    _LOGGER.info("Service clear_cache triggered")
    coordinators = _iter_coordinators(hass)
    manager = coordinators[0][1].csv_manager if coordinators else get_shared_csv_manager(hass)
    try:
        cleared = await manager.async_clear_cache()
        initialized = cleared and await manager.async_initialize()
    except Exception as err:
        _LOGGER.exception("CSV cache reset failed")
        raise HomeAssistantError(
            "Unable to reset the station cache",
            translation_domain=DOMAIN,
            translation_key="cache_reset_failed",
        ) from err
    if not cleared:
        _LOGGER.warning("CSV cache clear failed; skipping station refresh")
        raise HomeAssistantError(
            "Unable to reset the station cache",
            translation_domain=DOMAIN,
            translation_key="cache_reset_failed",
        )
    if not initialized:
        _LOGGER.warning("Cache cleared but CSV re-initialization failed; skipping station refresh")
        raise HomeAssistantError(
            "Unable to reset the station cache",
            translation_domain=DOMAIN,
            translation_key="cache_reset_failed",
        )

    issue_registry.async_delete_issue(hass, DOMAIN, CSV_REGISTRY_STALE_ISSUE)
    await async_refresh_coordinators(hass, coordinators, "Cache reset")


async def _handle_clear_station_cache(hass: HomeAssistant, call: ServiceCall) -> None:
    """Clear the cache and price history for the selected loaded stations."""
    coordinators = _targeted_coordinators(hass, call)
    requested = {station_id.strip() for station_id in call.data["station_ids"]}
    if not coordinators or requested != {coordinator.station_id for _, coordinator in coordinators}:
        raise ServiceValidationError(
            "One or more station IDs do not match a loaded station",
            translation_domain=DOMAIN,
            translation_key="invalid_station_cache_ids",
        )
    for _, coordinator in coordinators:
        try:
            await coordinator.async_clear_station_cache()
        except OSError as err:
            raise HomeAssistantError(
                "Unable to reset the station price cache",
                translation_domain=DOMAIN,
                translation_key="station_cache_reset_failed",
                translation_placeholders={"station_id": coordinator.station_id},
            ) from err


def _google_maps_url(latitude: float | None, longitude: float | None) -> str | None:
    if latitude is None or longitude is None:
        return None
    return f"https://www.google.com/maps/search/?api=1&query={latitude},{longitude}"


def _comparison_fuels(
    coordinator: CarburantiDataUpdateCoordinator, payload: ProcessedPayload
) -> dict[str, dict[str, Any]]:
    """Build the fuel prices and metadata shown for a station."""
    station_options = {
        **getattr(getattr(coordinator, "config_entry", None), "options", {}),
        **coordinator.subentry.data,
    }
    configured_stale_hours = station_options.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS)
    fuels: dict[str, dict[str, Any]] = {}
    for fuel_key, fuel_info in payload.get("fuels", {}).items():
        fuel_name_raw = fuel_key.rsplit("_", 1)[0]
        meta = price_metadata(
            price=fuel_info.get("price"),
            previous_price=fuel_info.get("previous_price"),
            last_update=fuel_info.get("last_update"),
            stale_hours=configured_stale_hours,
            fuel_name=fuel_name_raw,
        )
        history_meta = price_history_metadata(
            fuel_info.get("price"), fuel_info.get("price_history")
        )
        fuels[fuel_key] = {
            "price": fuel_info.get("price"),
            "unit": fuel_unit(fuel_name_raw),
            "previous_price": fuel_info.get("previous_price"),
            "price_changed_at": fuel_info.get("price_changed_at"),
            "service_mode": ServiceMode.SELF if fuel_info.get("is_self") else ServiceMode.SERVED,
            "last_update": fuel_info.get("last_update"),
            **meta,
            "is_30d_low": history_meta["is_30d_low"],
            "vs_avg_30d_pct": history_meta["vs_avg_30d_pct"],
        }
    prices_by_fuel: dict[str, dict[str, float]] = {}
    for key, fuel in fuels.items():
        price = finite_price(fuel["price"])
        if price is not None and price > 0:
            prices_by_fuel.setdefault(key.rsplit("_", 1)[0].casefold(), {})[
                fuel["service_mode"]
            ] = price
    for key, fuel in fuels.items():
        modes = prices_by_fuel.get(key.rsplit("_", 1)[0].casefold(), {})
        if ServiceMode.SELF in modes and ServiceMode.SERVED in modes:
            fuel["self_served_spread_eur"] = round(
                modes[ServiceMode.SERVED] - modes[ServiceMode.SELF], 3
            )
    return fuels


def _rank_station_fuels(
    subentry_id: str,
    station_info: ProcessedStationInfo,
    station: Mapping[str, Any],
    *,
    is_open: bool | None,
    origin: tuple[float, float] | None,
    fuel_filter: str,
    service_mode: ServiceMode,
    fuel_family: str | None,
) -> Iterator[dict[str, Any]]:
    """Yield the station's prices that qualify for the ranking."""
    distance_km: float | None = None
    latitude = as_coordinate(station_info.get("latitude"), -90, 90)
    longitude = as_coordinate(station_info.get("longitude"), -180, 180)
    google_maps_url = _google_maps_url(latitude, longitude)
    if origin is not None and latitude is not None and longitude is not None:
        distance_km = round(haversine_distance_km(*origin, latitude, longitude), 2)
    station_id = station["station_id"]
    location = {
        "latitude": latitude,
        "longitude": longitude,
        "google_maps_url": google_maps_url,
        "waze_url": (
            f"https://waze.com/ul?ll={latitude},{longitude}&navigate=yes"
            if google_maps_url
            else None
        ),
        "osservaprezzi_url": osservaprezzi_url(station_id) if station_id is not None else None,
    }

    for fuel_key, fuel_entry in station["fuels"].items():
        price = finite_price(fuel_entry.get("price"))
        if price is None or price <= 0:
            continue
        if service_mode != ServiceMode.ANY and service_mode != fuel_entry["service_mode"]:
            continue
        fuel_name_raw = fuel_key.rsplit("_", 1)[0]
        display_fuel = fuel_display_name(fuel_name_raw)
        if not _matches_fuel_type(fuel_key, fuel_filter):
            continue
        if fuel_family and not matches_fuel_family(fuel_name_raw, fuel_family):
            continue
        row: dict[str, Any] = {
            "subentry_id": subentry_id,
            "station_id": station["station_id"],
            "station_name": station["station_name"],
            "brand": station["brand"],
            "address": station["address"],
            "fuel_key": fuel_key,
            "fuel_name": display_fuel,
            "service_mode": fuel_entry["service_mode"],
            "price": price,
            "unit": fuel_entry["unit"],
            "price_is_stale": fuel_entry["price_is_stale"],
            "price_is_suspect": fuel_entry["price_is_suspect"],
            "vs_avg_30d_pct": fuel_entry["vs_avg_30d_pct"],
            "last_update": fuel_entry["last_update"],
            "price_delta": fuel_entry["price_delta"],
            "price_direction": fuel_entry["price_direction"],
            "is_30d_low": fuel_entry["is_30d_low"],
            "is_open": is_open,
            **location,
        }
        if "self_served_spread_eur" in fuel_entry:
            row["self_served_spread_eur"] = fuel_entry["self_served_spread_eur"]
        if distance_km is not None:
            row["distance_km"] = distance_km
        yield row


def _matches_fuel_type(fuel_key: str, fuel_filter: str) -> bool:
    if not fuel_filter:
        return True
    fuel_name_raw = fuel_key.rsplit("_", 1)[0]
    display_fuel = fuel_display_name(fuel_name_raw)
    return fuel_filter in fuel_name_raw.casefold() or fuel_filter in display_fuel.casefold()


def _evaluate_station_open_state(
    payload: ProcessedPayload,
    now: datetime,
    holidays: frozenset[str],
    minutes: int,
    only_open: bool,
) -> tuple[bool | None, bool, bool]:
    """Return (currently_open, passes_open_filter, self_only_open) in one schedule pass."""
    schedule = payload.get("opening_hours", [])
    has_hours = has_valid_opening_hours(payload)
    if minutes:
        change_type, change_time = compute_next_change(schedule, now, holidays)
        is_open = change_type in (ScheduleChangeType.CLOSES_AT, ScheduleChangeType.ALWAYS_OPEN)
        currently_open = is_open if has_hours else None
        passes_staffed = change_type == ScheduleChangeType.ALWAYS_OPEN or (
            change_type == ScheduleChangeType.CLOSES_AT
            and change_time is not None
            and change_time.timestamp() - now.timestamp()
            >= timedelta(minutes=minutes).total_seconds()
        )
        if passes_staffed:
            return currently_open, True, False
        if is_self_service_h24_for_date(schedule, now.date(), holidays):
            return currently_open, False, True
        return currently_open, False, False

    currently_open = is_station_open(schedule, now, holidays) if has_hours else None
    if not only_open:
        return currently_open, True, False
    if currently_open is True:
        return currently_open, True, False
    if is_self_service_h24_for_date(schedule, now.date(), holidays):
        return currently_open, False, True
    return currently_open, False, False


def _sort_comparison(ranking: list[dict[str, Any]], sort_by: str) -> None:
    def sort_key(row: dict[str, Any]) -> tuple[float, float, float, float, str]:
        updated = parse_price_update(row["last_update"])
        freshness = -updated.timestamp() if updated is not None else float("inf")
        if sort_by == "freshness":
            primary = freshness
        else:
            raw = row.get(_SORT_FIELDS.get(sort_by, "price"))
            primary = raw if raw is not None else float("inf")
        distance = row.get("distance_km")
        return (
            primary,
            row["price"],
            freshness,
            distance if distance is not None else float("inf"),
            str(row.get("station_id") or ""),
        )

    ranking.sort(key=sort_key)


def _price_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cheapest = min(rows, key=lambda row: row["price"], default=None)
    most_expensive = max(rows, key=lambda row: row["price"], default=None)
    return {
        "cheapest": cheapest,
        "most_expensive": most_expensive,
        "average_price": round(mean(row["price"] for row in rows), 3) if rows else None,
        "spread_eur": round(most_expensive["price"] - cheapest["price"], 3)
        if cheapest is not None and most_expensive is not None
        else None,
    }


async def _handle_compare_stations(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Compare station offers with optional outlay and travel costs."""
    data = call.data
    fuel_filter = data.get("fuel_type", "").strip().casefold()
    service_mode = data.get("service_mode", ServiceMode.ANY)
    sort_by = data.get("sort_by", "price")
    origin = _resolve_origin_coordinates(hass, data)
    if sort_by == "distance" and origin is None:
        raise ServiceValidationError(
            "Sorting by distance requires an origin.",
            translation_domain=DOMAIN,
            translation_key="distance_sort_requires_origin",
        )

    comparison: dict[str, Any] = {}
    ranking: list[dict[str, Any]] = []
    now = dt_util.now()
    counts = dict.fromkeys(("closed", "stale", "suspect"), 0)
    brands = normalized_brands(data.get("brands", ()))
    exclude_brands = normalized_brands(data.get("exclude_brands", ()))
    required_services = {STATION_SERVICES[name] for name in data.get("required_services", ())}
    by_unit: dict[str, list[dict[str, Any]]] = {}
    quantities: dict[str, float] = {}
    for subentry_id, coordinator in _targeted_coordinators(hass, call):
        if not (payload := coordinator.data):
            continue
        station_info = payload["station_info"]
        brand = station_info.get("brand")
        station_type = station_info.get("station_type")
        if (
            not brand_matches(brand, brands, exclude_brands)
            or not station_type_matches(station_type, data.get("station_type", ""))
            or (
                required_services
                and not required_services <= _get_available_service_ids(payload.get("services", []))
            )
        ):
            continue
        raw_id = station_info.get("id")
        station = {
            "station_name": station_display_name(station_info, subentry_id),
            "station_id": str(raw_id) if raw_id is not None else None,
            "brand": brand,
            "address": station_info.get("address"),
            "station_type": station_type,
            "fuels": _comparison_fuels(coordinator, payload),
        }
        comparison[subentry_id] = station

        options = getattr(getattr(coordinator, "config_entry", None), "options", {})
        subentry = getattr(coordinator, "subentry", None)
        holidays = station_holidays(options, subentry.data if subentry is not None else {})
        currently_open, passes_open_filter, self_only_open = _evaluate_station_open_state(
            payload,
            now,
            holidays,
            data.get("open_for_minutes", 0),
            data.get("only_open", False),
        )
        profile = options if data.get("use_vehicle_profile", False) else {}
        quantity = data.get("quantity", profile.get(CONF_DEFAULT_REFUEL_QUANTITY, 0.0))
        quantities[subentry_id] = quantity
        consumption = data.get("consumption_per_100km", profile.get(CONF_DEFAULT_CONSUMPTION))
        legs = 2 if data.get("round_trip", True) else 1
        for row in _rank_station_fuels(
            subentry_id,
            station_info,
            station,
            is_open=currently_open,
            origin=origin,
            fuel_filter=fuel_filter,
            service_mode=service_mode,
            fuel_family=data.get("fuel_family"),
        ):
            row_open = passes_open_filter or (
                self_only_open and row["service_mode"] == ServiceMode.SELF
            )
            if not row_open:
                counts["closed"] += 1
            elif data.get("exclude_stale") and row["price_is_stale"]:
                counts["stale"] += 1
            elif data.get("exclude_suspect") and row["price_is_suspect"]:
                counts["suspect"] += 1
            else:
                if quantity > 0:
                    row["estimated_total_eur"] = round(row["price"] * quantity, 2)
                    if consumption is not None and "distance_km" in row:
                        detour_cost = row["distance_km"] * legs * consumption * row["price"] / 100
                        row["detour_cost_eur"] = round(detour_cost, 2)
                        row["net_total_eur"] = round(row["price"] * quantity + detour_cost, 2)
                ranking.append(row)
                by_unit.setdefault(row["unit"], []).append(row)

    savings_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in ranking:
        raw_fuel = row["fuel_key"].rsplit("_", 1)[0]
        group_key = (row["unit"], fuel_family(raw_fuel))
        savings_groups.setdefault(group_key, []).append(row)
    for rows in savings_groups.values():
        reference = max(row["price"] for row in rows)
        for row in rows:
            quantity = quantities.get(row["subentry_id"], 0.0)
            if quantity > 0:
                savings = (reference - row["price"]) * quantity
                row["savings_eur"] = round(savings, 2)
                if "net_total_eur" in row:
                    row["net_savings_eur"] = round(reference * quantity - row["net_total_eur"], 2)

    _sort_comparison(ranking, sort_by)
    summary = _price_summary(ranking if len(by_unit) <= 1 else [])
    if len(by_unit) > 1:
        summary["by_unit"] = {unit: _price_summary(rows) for unit, rows in by_unit.items()}
    summary.update({f"excluded_{reason}_count": count for reason, count in counts.items()})
    summary["eligible_count"] = len(ranking)
    return cast(
        "ServiceResponse",
        {"stations": comparison, "ranking": ranking[: data.get("limit")], "summary": summary},
    )


async def _handle_get_price_history(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Return stored observations for each selected station and fuel."""
    fuel_filter = call.data.get("fuel_type", "").strip().casefold()
    service_mode = call.data.get("service_mode", ServiceMode.ANY)
    stations: dict[str, Any] = {}
    for subentry_id, coordinator in _targeted_coordinators(hass, call):
        if not (payload := coordinator.data):
            continue
        fuels = {}
        for key, fuel in payload["fuels"].items():
            mode = ServiceMode.SELF if fuel.get("is_self") else ServiceMode.SERVED
            if (service_mode == ServiceMode.ANY or mode == service_mode) and _matches_fuel_type(
                key, fuel_filter
            ):
                fuels[key] = {
                    "price_history": fuel.get("price_history", []),
                    "service_mode": mode,
                    "unit": fuel_unit(key.rsplit("_", 1)[0]),
                }
        stations[subentry_id] = {"station_id": coordinator.station_id, "fuels": fuels}
    return cast("ServiceResponse", {"stations": stations})


async def _handle_preview_station(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Fetch a live station without changing the configured stations."""
    station_id = call.data["station_id"].strip()
    if not station_id:
        raise ServiceValidationError(
            "A station ID is required",
            translation_domain=DOMAIN,
            translation_key="missing_station_id",
        )
    try:
        payload = await fetch_station_data(hass, station_id, max_wait=INTERACTIVE_MAX_WAIT_SECONDS)
    except aiohttp.ClientResponseError as err:
        if err.status == 404:
            raise ServiceValidationError(
                "Station not found",
                translation_domain=DOMAIN,
                translation_key="preview_station_not_found",
            ) from err
        if err.status == 429:
            raise HomeAssistantError(
                "Station API rate limit reached",
                translation_domain=DOMAIN,
                translation_key="preview_rate_limited",
            ) from err
        raise _preview_unavailable() from err
    except (aiohttp.ClientError, TimeoutError) as err:
        raise _preview_unavailable() from err

    manager = get_shared_csv_manager(hass)
    if not manager.is_data_available(station_id):
        await manager.async_initialize(station_id=station_id)
    registry = manager.get_station_by_id(station_id)
    return cast(
        "ServiceResponse", {**payload, "registry": dict(registry) if registry is not None else None}
    )


def _preview_unavailable() -> HomeAssistantError:
    return HomeAssistantError(
        "Could not retrieve station data",
        translation_domain=DOMAIN,
        translation_key="preview_station_unavailable",
    )


async def _handle_refresh_prices(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Refresh prices for the selected active stations."""
    coordinators = _targeted_coordinators(hass, call)
    if not coordinators:
        raise ServiceValidationError(
            "No matching active Osservaprezzi entries",
            translation_domain=DOMAIN,
            translation_key="no_matching_entries",
        )

    continue_on_error = call.data.get("continue_on_error", False)
    failed_ids = await async_refresh_coordinators(
        hass, coordinators, "Price refresh", continue_on_error=continue_on_error
    )
    failed = set(failed_ids)
    refreshed_station_ids = [
        coordinator.station_id
        for _, coordinator in coordinators
        if coordinator.station_id not in failed
    ]
    return cast(
        "ServiceResponse",
        {
            "refreshed_station_ids": refreshed_station_ids,
            "refreshed_count": len(refreshed_station_ids),
            **(
                {"failed_station_ids": failed_ids, "failed_count": len(failed_ids)}
                if continue_on_error
                else {}
            ),
        },
    )


async def _handle_search_registry(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Search the shared official station registry by location or text."""
    try:
        manager = get_shared_csv_manager(hass)
        snapshot = await manager.async_ensure_registry(allow_stale=True)
    except RegistryUnavailableError as err:
        raise HomeAssistantError(
            "The station registry is unavailable",
            translation_domain=DOMAIN,
            translation_key="registry_unavailable",
        ) from err

    origin = _resolve_origin_coordinates(hass, call.data)
    destination = call.data.get("destination")
    corridor_width = call.data.get("corridor_width_km")
    if (destination is not None or corridor_width is not None) and (
        origin is None or destination is None or corridor_width is None
    ):
        raise ServiceValidationError(
            "A corridor needs an origin, a destination and a width.",
            translation_domain=DOMAIN,
            translation_key="incomplete_corridor",
        )
    municipality = str(call.data.get("municipality", ""))
    province = str(call.data.get("province", ""))
    configured_station_ids = {
        str(subentry.data[CONF_STATION_ID])
        for entry in hass.config_entries.async_entries(DOMAIN)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_TYPE_STATION
    }
    limit = call.data.get("limit", 20)
    exclude_ids = configured_station_ids if call.data.get("exclude_configured", False) else ()
    stations = (
        await manager.async_stations_for_province(snapshot, province)
        if province
        else snapshot.stations
    )
    if origin is not None:
        radius_km = call.data.get("radius_km", 5.0)
        if "radius_km" not in call.data and "location" in call.data:
            radius = call.data["location"].get("radius")
            if (
                isinstance(radius, (int, float))
                and not isinstance(radius, bool)
                and 0 < radius <= 200_000
            ):
                radius_km = radius / 1000 or 5.0
        effective_radius = (
            corridor_width if destination is not None and corridor_width is not None else radius_km
        )
        resolved_destination = (
            _require_origin_coordinates(destination) if destination is not None else None
        )
        if find_nearby_stations is _DEFAULT_FIND_NEARBY_STATIONS:
            candidates, total_matches = await hass.async_add_executor_job(
                partial(
                    find_nearby_stations_with_count,
                    stations,
                    latitude=origin[0],
                    longitude=origin[1],
                    radius_km=effective_radius,
                    destination=resolved_destination,
                    municipality=municipality,
                    province=province,
                    text_filter=str(call.data.get("query", "")),
                    station_type=str(call.data.get("station_type", "")),
                    brands=call.data.get("brands", ()),
                    exclude_brands=call.data.get("exclude_brands", ()),
                    limit=limit,
                    exclude_station_ids=exclude_ids,
                )
            )
        else:
            all_candidates = await hass.async_add_executor_job(
                partial(
                    find_nearby_stations,
                    stations,
                    latitude=origin[0],
                    longitude=origin[1],
                    radius_km=effective_radius,
                    destination=resolved_destination,
                    municipality=municipality,
                    province=province,
                    text_filter=str(call.data.get("query", "")),
                    station_type=str(call.data.get("station_type", "")),
                    brands=call.data.get("brands", ()),
                    exclude_brands=call.data.get("exclude_brands", ()),
                    limit=None,
                )
            )
            if exclude_ids:
                all_candidates = tuple(c for c in all_candidates if c.station_id not in exclude_ids)
            total_matches = len(all_candidates)
            candidates = all_candidates[:limit]
    else:
        if find_stations_by_area is _DEFAULT_FIND_STATIONS_BY_AREA:
            candidates, total_matches = await hass.async_add_executor_job(
                partial(
                    find_stations_by_area_with_count,
                    stations,
                    municipality=municipality,
                    province=province,
                    text_filter=str(call.data.get("query", "")),
                    station_type=str(call.data.get("station_type", "")),
                    brands=call.data.get("brands", ()),
                    exclude_brands=call.data.get("exclude_brands", ()),
                    limit=limit,
                    exclude_station_ids=exclude_ids,
                )
            )
        else:
            all_candidates = await hass.async_add_executor_job(
                partial(
                    find_stations_by_area,
                    stations,
                    municipality=municipality,
                    province=province,
                    text_filter=str(call.data.get("query", "")),
                    station_type=str(call.data.get("station_type", "")),
                    brands=call.data.get("brands", ()),
                    exclude_brands=call.data.get("exclude_brands", ()),
                    limit=None,
                )
            )
            if exclude_ids:
                all_candidates = tuple(c for c in all_candidates if c.station_id not in exclude_ids)
            total_matches = len(all_candidates)
            candidates = all_candidates[:limit]
    return {
        "results": [
            {
                "station_id": candidate.station_id,
                "name": candidate.name,
                "brand": candidate.brand,
                "address": candidate.address,
                "municipality": candidate.municipality,
                "province": candidate.province,
                "station_type": candidate.station_type,
                "configured": candidate.station_id in configured_station_ids,
                "latitude": candidate.latitude,
                "longitude": candidate.longitude,
                "google_maps_url": _google_maps_url(candidate.latitude, candidate.longitude),
                "osservaprezzi_url": osservaprezzi_url(candidate.station_id),
                **(
                    {"distance_km": round(candidate.distance_km, 2)}
                    if candidate.distance_km is not None
                    else {}
                ),
            }
            for candidate in candidates
        ],
        "result_count": len(candidates),
        "total_matches": total_matches,
        "truncated": total_matches > len(candidates),
        "registry_updated": (
            snapshot.updated_at.isoformat() if snapshot.updated_at is not None else None
        ),
        "registry_is_stale": snapshot.is_stale,
    }


def async_register_services(hass: HomeAssistant) -> None:
    """Register integration services once per Home Assistant instance."""
    domain_data = get_domain_data(hass)
    if domain_data.services_registered:
        return

    admin_registrations = (
        (SERVICE_FORCE_CSV_UPDATE, _handle_force_csv_update),
        (SERVICE_CLEAR_CACHE, _handle_clear_cache),
    )
    for name, admin_handler in admin_registrations:
        async_register_admin_service(hass, DOMAIN, name, partial(admin_handler, hass))

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_CLEAR_STATION_CACHE,
        partial(_handle_clear_station_cache, hass),
        # voluptuous.Schema fulfills the schema protocol at runtime; HA types
        # its helpers against its own probatio fork.
        cast("VolSchemaType", _CLEAR_STATION_CACHE_SCHEMA),
    )

    registrations: tuple[tuple[str, Callable[..., Any], dict[str, Any]], ...] = (
        (
            SERVICE_COMPARE_STATIONS,
            _handle_compare_stations,
            {"schema": _COMPARE_STATIONS_SCHEMA, "supports_response": SupportsResponse.ONLY},
        ),
        (
            SERVICE_PREVIEW_STATION,
            _handle_preview_station,
            {"schema": _PREVIEW_STATION_SCHEMA, "supports_response": SupportsResponse.ONLY},
        ),
        (
            SERVICE_GET_PRICE_HISTORY,
            _handle_get_price_history,
            {"schema": _GET_PRICE_HISTORY_SCHEMA, "supports_response": SupportsResponse.ONLY},
        ),
        (
            SERVICE_REFRESH_PRICES,
            _handle_refresh_prices,
            {"schema": _REFRESH_PRICES_SCHEMA, "supports_response": SupportsResponse.OPTIONAL},
        ),
        (
            SERVICE_SEARCH_REGISTRY,
            _handle_search_registry,
            {"schema": _SEARCH_REGISTRY_SCHEMA, "supports_response": SupportsResponse.ONLY},
        ),
    )
    for name, handler, options in registrations:
        hass.services.async_register(DOMAIN, name, partial(handler, hass), **options)
    domain_data.services_registered = (
        *(name for name, _ in admin_registrations),
        SERVICE_CLEAR_STATION_CACHE,
        *(name for name, _, _ in registrations),
    )
