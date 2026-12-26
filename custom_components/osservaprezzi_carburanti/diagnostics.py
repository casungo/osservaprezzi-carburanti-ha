"""Privacy-safe diagnostics for Osservaprezzi Carburanti."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from platform import python_version
from typing import TYPE_CHECKING, Any

from homeassistant import const as ha_const
from homeassistant.components.diagnostics import async_redact_data

from .api import api_request_status
from .const import (
    ATTR_PRICE_IS_STALE,
    CONF_CRON_EXPRESSION,
    CONF_MARKET_SUMMARY_ENABLED,
    CONF_MARKET_SUMMARY_EXCLUDE_STALE,
    CONF_MARKET_SUMMARY_EXCLUDE_SUSPECT,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MARKET_SUMMARY_SERVICE_MODE,
    CONF_MIGRATED_TO_HUB,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_CRON_EXPRESSION,
    DEFAULT_MARKET_SUMMARY_ENABLED,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_SUSPECT,
    DEFAULT_MARKET_SUMMARY_SERVICE_MODE,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    HUB_UNIQUE_ID,
    MARKET_SUMMARY_FUELS,
    SUBENTRY_TYPE_STATION,
)
from .cron_helper import CronSimError, get_next_run_time
from .csv_manager import get_shared_csv_manager
from .data_helpers import fuel_display_name, market_fuel_slug, normalize_service_mode
from .price_metadata import finite_price, price_metadata

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import device_registry as dr

    from .runtime import OsservaprezziConfigEntry, StationRuntimeData

_DIAGNOSTIC_CONFIG_KEYS = {
    CONF_CRON_EXPRESSION,
    CONF_MARKET_SUMMARY_ENABLED,
    CONF_MARKET_SUMMARY_EXCLUDE_STALE,
    CONF_MARKET_SUMMARY_EXCLUDE_SUSPECT,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MARKET_SUMMARY_SERVICE_MODE,
    CONF_MIGRATED_TO_HUB,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
}


def _integration_version() -> str:
    manifest = Path(__file__).with_name("manifest.json")
    return str(json.loads(manifest.read_text(encoding="utf-8"))["version"])


async def _diagnostic_versions() -> dict[str, str]:
    return {
        "integration_version": await asyncio.to_thread(_integration_version),
        "ha_version": str(ha_const.__version__),
        "python_version": python_version(),
    }


def _redact_config(data: Mapping[str, Any]) -> dict[str, Any]:
    return async_redact_data(
        {key: data[key] for key in _DIAGNOSTIC_CONFIG_KEYS if key in data},
        {CONF_STATION_ID},
    )


def _market_fuels_with_prices(station: StationRuntimeData, counts: Mapping[str, int]) -> set[str]:
    fuels = (station.coordinator.data or {}).get("fuels", {})
    if not isinstance(fuels, dict):
        return set()

    available = set()
    for key, info in fuels.items():
        if not isinstance(key, str) or not isinstance(info, dict):
            continue
        name, _, mode = key.rpartition("_")
        fuel = market_fuel_slug(name)
        if fuel not in counts:
            fuel = market_fuel_slug(fuel_display_name(name))
        if fuel not in counts or normalize_service_mode(mode) not in (
            "self",
            "served",
        ):
            continue
        price = finite_price(info.get("price"))
        if price is not None and price > 0:
            available.add(fuel)
    return available


def _hub_diagnostics(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    stations: Mapping[str, StationRuntimeData],
    *,
    loaded: bool,
) -> dict[str, Any]:
    # Count availability before applying the Market Summary filters.
    options = entry.options
    selected_fuels = [
        fuel.strip()
        for fuel in options.get(CONF_MARKET_SUMMARY_FUELS, [])
        if market_fuel_slug(fuel)
    ]
    counts = dict.fromkeys((*MARKET_SUMMARY_FUELS, *map(market_fuel_slug, selected_fuels)), 0)
    for station in stations.values():
        for fuel in _market_fuels_with_prices(station, counts):
            counts[fuel] += 1

    return {
        "entry": {"data": _redact_config(entry.data), "options": _redact_config(options)},
        "loaded": loaded,
        "station_count": sum(
            subentry.subentry_type == SUBENTRY_TYPE_STATION
            for subentry in entry.subentries.values()
        ),
        "market_summary": {
            "enabled": options.get(CONF_MARKET_SUMMARY_ENABLED, DEFAULT_MARKET_SUMMARY_ENABLED),
            "selected_fuels": selected_fuels,
            "service_mode": options.get(
                CONF_MARKET_SUMMARY_SERVICE_MODE, DEFAULT_MARKET_SUMMARY_SERVICE_MODE
            ),
            "exclude_stale": options.get(
                CONF_MARKET_SUMMARY_EXCLUDE_STALE, DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE
            ),
            "exclude_suspect": options.get(
                CONF_MARKET_SUMMARY_EXCLUDE_SUSPECT, DEFAULT_MARKET_SUMMARY_EXCLUDE_SUSPECT
            ),
            "valid_station_counts": counts,
        },
        "registry": get_shared_csv_manager(hass).registry_status(),
        "api": api_request_status(hass),
    }


def _station_diagnostics(
    entry: OsservaprezziConfigEntry,
    subentry_data: Mapping[str, Any],
    station: StationRuntimeData | None,
) -> dict[str, Any]:
    if station is None:
        return {"data": _redact_config(subentry_data), "coordinator": None}

    coordinator = station.coordinator
    data = coordinator.data or {}
    fuels = data.get("fuels", {})
    services = data.get("services", [])
    opening_hours = data.get("opening_hours", [])
    station_options = {**entry.options, **subentry_data}
    try:
        next_refresh = (
            station.next_scheduled_refresh
            or get_next_run_time(station_options.get(CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION))
        ).isoformat()
    except CronSimError, StopIteration, TypeError, ValueError:
        next_refresh = None
    stale_hours = int(station_options.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS))
    stale_count = (
        sum(
            price_metadata(
                price=None,
                previous_price=None,
                last_update=fuel.get("last_update"),
                stale_hours=stale_hours,
            )[ATTR_PRICE_IS_STALE]
            is True
            for fuel in fuels.values()
            if isinstance(fuel, dict)
        )
        if isinstance(fuels, dict)
        else 0
    )
    return {
        "data": _redact_config(subentry_data),
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_refresh_from_cache": coordinator.last_refresh_from_cache,
            "station_not_found": coordinator.station_not_found,
            "missing_from_registry": (
                bool(data)
                and not coordinator.station_not_found
                and coordinator.csv_manager.is_data_available(coordinator.station_id)
                and coordinator.csv_manager.get_station_by_id(coordinator.station_id) is None
            ),
            "data_last_update": data.get("last_update"),
            "stale_fuel_count": stale_count,
            "next_scheduled_refresh": next_refresh,
            "has_data": bool(coordinator.data),
            "fuel_count": len(fuels) if isinstance(fuels, dict) else 0,
            "service_count": len(services) if isinstance(services, list) else 0,
            "opening_hours_count": len(opening_hours) if isinstance(opening_hours, list) else 0,
        },
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
) -> dict[str, Any]:
    """Return hub and station diagnostics without station identity or location."""
    runtime = getattr(entry, "runtime_data", None)
    stations = runtime.stations if runtime is not None else {}
    return {
        **await _diagnostic_versions(),
        **_hub_diagnostics(hass, entry, stations, loaded=runtime is not None),
        "stations": {
            subentry_id: _station_diagnostics(entry, subentry.data, stations.get(subentry_id))
            for subentry_id, subentry in entry.subentries.items()
            if subentry.subentry_type == SUBENTRY_TYPE_STATION
        },
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    device: dr.DeviceEntry,
) -> dict[str, Any]:
    """Return privacy-safe diagnostics scoped to one device."""
    runtime = getattr(entry, "runtime_data", None)
    stations = runtime.stations if runtime is not None else {}
    versions = await _diagnostic_versions()
    if (DOMAIN, HUB_UNIQUE_ID) in device.identifiers:
        return {**versions, **_hub_diagnostics(hass, entry, stations, loaded=runtime is not None)}

    for subentry_id, subentry in entry.subentries.items():
        if (DOMAIN, str(subentry.data.get(CONF_STATION_ID, ""))) in device.identifiers:
            station = stations.get(subentry_id)
            return {
                **versions,
                "loaded": station is not None,
                "station": _station_diagnostics(entry, subentry.data, station),
                "registry": get_shared_csv_manager(hass).registry_status(),
            }
    return {**versions, "loaded": False, "station": None}
