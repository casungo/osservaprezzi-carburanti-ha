"""Integration-wide actions for station prices and registry maintenance."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Mapping
from functools import partial
from typing import Any, cast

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
from homeassistant.helpers.typing import VolSchemaType
from homeassistant.util import dt as dt_util

from .api import INTERACTIVE_MAX_WAIT_SECONDS, api_backoff_remaining_seconds
from .const import (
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
    SERVICE_REFRESH_PRICES,
    SERVICE_SEARCH_REGISTRY,
    SUBENTRY_TYPE_STATION,
    ServiceMode,
)
from .coordinator import CarburantiDataUpdateCoordinator
from .csv_manager import RegistryUnavailableError, get_shared_csv_manager
from .data_helpers import (
    as_coordinate,
    fuel_display_name,
    fuel_unit,
    osservaprezzi_url,
    parse_coordinate,
    station_display_name,
)
from .discovery import find_nearby_stations, find_stations_by_area, haversine_distance_km
from .models import ProcessedPayload, ProcessedStationInfo
from .price_metadata import finite_price, price_history_metadata, price_metadata
from .runtime import get_domain_data
from .schedule import has_valid_opening_hours, is_station_open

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


_COMPARE_STATIONS_SCHEMA = vol.Schema(
    {
        **_STATION_TARGET_FIELDS,
        vol.Optional("fuel_type", default=""): str,
        vol.Optional("station_ids"): _STATION_IDS,
        vol.Optional("limit"): _comparison_limit,
        vol.Optional("service_mode", default=ServiceMode.ANY): vol.In(list(ServiceMode)),
        vol.Optional("exclude_stale", default=False): bool,
        vol.Optional("only_open", default=False): bool,
        vol.Optional("quantity", default=0.0): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Optional("sort_by", default="price"): vol.In(["price", "distance"]),
        vol.Optional("zone"): cv.entity_id,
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
_SEARCH_REGISTRY_SCHEMA = vol.Schema(
    {
        vol.Optional("radius_km"): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=200, min_included=False)
        ),
        vol.Optional("zone"): cv.entity_id,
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
    """Resolve an optional origin from a zone or location selector."""
    if zone := data.get("zone"):
        state = hass.states.get(zone)
        if state is None:
            raise ServiceValidationError(
                "Zone not found", translation_domain=DOMAIN, translation_key="zone_not_found"
            )
        return _require_origin_coordinates(state.attributes)
    if "location" in data:
        return _require_origin_coordinates(data["location"])
    return None


async def async_refresh_coordinators(
    hass: HomeAssistant,
    coordinators: list[tuple[str, CarburantiDataUpdateCoordinator]],
    action: str,
    *,
    continue_on_error: bool = False,
) -> list[str]:
    """Refresh each coordinator and return failed station IDs when requested."""
    failed_station_ids: list[str] = []
    for index, (entry_id, coordinator) in enumerate(coordinators):
        if api_backoff_remaining_seconds(hass) > INTERACTIVE_MAX_WAIT_SECONDS:
            skipped = [coord.station_id for _, coord in coordinators[index:]]
            failed_station_ids.extend(skipped)
            _LOGGER.warning(
                "Skipped %d station refresh(es) during API backoff after %s", len(skipped), action
            )
            break
        try:
            await coordinator.async_request_manual_refresh()
        except Exception:
            failed_station_ids.append(coordinator.station_id)
            _LOGGER.exception("Station refresh failed for entry %s after %s", entry_id, action)
        else:
            if not coordinator.last_update_success or coordinator.last_refresh_from_cache:
                failed_station_ids.append(coordinator.station_id)
                _LOGGER.warning(
                    "Station refresh did not retrieve prices for entry %s after %s",
                    entry_id,
                    action,
                )
            else:
                _LOGGER.info("%s completed for entry %s", action, entry_id)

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
        meta = price_metadata(
            price=fuel_info.get("price"),
            previous_price=fuel_info.get("previous_price"),
            last_update=fuel_info.get("last_update"),
            stale_hours=configured_stale_hours,
        )
        fuel_name_raw = fuel_key.rsplit("_", 1)[0]
        fuels[fuel_key] = {
            "price": fuel_info.get("price"),
            "unit": fuel_unit(fuel_name_raw),
            "previous_price": fuel_info.get("previous_price"),
            "price_changed_at": fuel_info.get("price_changed_at"),
            "service_mode": ServiceMode.SELF if fuel_info.get("is_self") else ServiceMode.SERVED,
            "last_update": fuel_info.get("last_update"),
            **meta,
            "is_30d_low": price_history_metadata(
                finite_price(fuel_info.get("price")), fuel_info.get("price_history")
            )["is_30d_low"],
        }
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
    exclude_stale: bool,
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
        if exclude_stale and fuel_entry.get("price_is_stale") is True:
            continue
        fuel_name_raw = fuel_key.rsplit("_", 1)[0]
        display_fuel = fuel_display_name(fuel_name_raw)
        if (
            fuel_filter
            and fuel_filter not in fuel_key.lower()
            and fuel_filter not in display_fuel.lower()
        ):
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
            "last_update": fuel_entry["last_update"],
            "price_delta": fuel_entry["price_delta"],
            "price_direction": fuel_entry["price_direction"],
            "is_30d_low": fuel_entry["is_30d_low"],
            "is_open": is_open,
            **location,
        }
        if distance_km is not None:
            row["distance_km"] = distance_km
        yield row


async def _handle_compare_stations(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Compare station prices and rank results by price or distance."""
    _LOGGER.info("Service compare_stations triggered")
    call_data = call.data
    fuel_filter = str(call_data.get("fuel_type", "")).strip().lower()
    service_mode = call_data.get("service_mode", ServiceMode.ANY)
    exclude_stale = bool(call_data.get("exclude_stale", False))
    only_open = bool(call_data.get("only_open", False))
    quantity = float(call_data.get("quantity", 0.0) or 0.0)
    sort_by = str(call_data.get("sort_by", "price"))
    origin = _resolve_origin_coordinates(hass, call_data)

    if sort_by == "distance" and origin is None:
        raise ServiceValidationError(
            "Sorting by distance requires a location or zone.",
            translation_domain=DOMAIN,
            translation_key="distance_sort_requires_origin",
        )

    comparison: dict[str, Any] = {}
    ranking: list[dict[str, Any]] = []
    now = dt_util.now()
    for subentry_id, coordinator in _targeted_coordinators(hass, call):
        if not (payload := coordinator.data):
            continue
        station_info = payload.get("station_info", {})
        raw_id = station_info.get("id")
        station_id = str(raw_id) if raw_id is not None else None
        station_name = station_display_name(station_info, subentry_id)
        fuels = _comparison_fuels(coordinator, payload)
        station = {
            "station_name": station_name,
            "station_id": station_id,
            "brand": station_info.get("brand"),
            "address": station_info.get("address"),
            "fuels": fuels,
        }
        comparison[subentry_id] = station

        is_open = (
            is_station_open(payload["opening_hours"], now)
            if has_valid_opening_hours(payload)
            else None
        )
        if only_open and is_open is not True:
            continue

        ranking.extend(
            _rank_station_fuels(
                subentry_id,
                station_info,
                station,
                is_open=is_open,
                origin=origin,
                fuel_filter=fuel_filter,
                service_mode=service_mode,
                exclude_stale=exclude_stale,
            )
        )

    if sort_by == "distance":
        ranking.sort(
            key=lambda item: (
                item.get("distance_km") is None,
                item.get("distance_km", float("inf")),
                item["price"],
            )
        )
    else:
        ranking.sort(key=lambda item: item["price"])

    if quantity > 0 and ranking:
        max_price_by_unit: dict[str, float] = {}
        for item in ranking:
            unit, price = item["unit"], item["price"]
            max_price_by_unit[unit] = max(max_price_by_unit.get(unit, price), price)
        for item in ranking:
            item["estimated_total_eur"] = round(item["price"] * quantity, 2)
            item["savings_eur"] = round(
                (max_price_by_unit[item["unit"]] - item["price"]) * quantity, 2
            )

    return cast(
        ServiceResponse, {"stations": comparison, "ranking": ranking[: call_data.get("limit")]}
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
        ServiceResponse,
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
    municipality = str(call.data.get("municipality", ""))
    province = str(call.data.get("province", ""))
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
        search = partial(
            find_nearby_stations,
            snapshot.stations,
            latitude=origin[0],
            longitude=origin[1],
            radius_km=radius_km,
            municipality=municipality,
            province=province,
            text_filter=str(call.data.get("query", "")),
            station_type=str(call.data.get("station_type", "")),
            limit=None,
        )
    else:
        stations = (
            await manager.async_stations_for_province(snapshot, province)
            if province
            else snapshot.stations
        )
        search = partial(
            find_stations_by_area,
            stations,
            municipality=municipality,
            province=province,
            text_filter=str(call.data.get("query", "")),
            station_type=str(call.data.get("station_type", "")),
            limit=None,
        )
    candidates = await hass.async_add_executor_job(search)
    configured_station_ids = {
        str(subentry.data[CONF_STATION_ID])
        for entry in hass.config_entries.async_entries(DOMAIN)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_TYPE_STATION
    }
    limit = call.data.get("limit", 20)
    if call.data.get("exclude_configured", False):
        candidates = tuple(
            candidate
            for candidate in candidates
            if candidate.station_id not in configured_station_ids
        )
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
            for candidate in candidates[:limit]
        ],
        "result_count": min(len(candidates), limit),
        "total_matches": len(candidates),
        "truncated": len(candidates) > limit,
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
        cast(VolSchemaType, _CLEAR_STATION_CACHE_SCHEMA),
    )

    registrations: tuple[tuple[str, Callable[..., Any], dict[str, Any]], ...] = (
        (
            SERVICE_COMPARE_STATIONS,
            _handle_compare_stations,
            {"schema": _COMPARE_STATIONS_SCHEMA, "supports_response": SupportsResponse.ONLY},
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
