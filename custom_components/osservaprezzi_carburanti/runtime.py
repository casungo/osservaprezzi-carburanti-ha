from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.util.hass_dict import HassDict, HassKey

from .const import DOMAIN

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from homeassistant.core import HomeAssistant

    from .api import _RequestLimit
    from .coordinator import CarburantiDataUpdateCoordinator
    from .csv_manager import CSVStationManager
    from .models import StationPayload


@dataclass
class OsservaprezziDomainData:
    """Resources shared across config entries."""

    csv_manager: CSVStationManager | None = None
    csv_update_listener: Callable[[], None] | None = None
    api_request_limit: _RequestLimit | None = None
    services_registered: tuple[str, ...] = ()
    validated_stations: dict[str, tuple[float, StationPayload]] = field(default_factory=dict)


DATA_KEY: HassKey[OsservaprezziDomainData] = HassKey(DOMAIN)


def get_domain_data(hass: HomeAssistant) -> OsservaprezziDomainData:
    """Return the resources shared by this Home Assistant instance."""
    if not isinstance(getattr(hass, "data", None), dict):
        hass.data = HassDict()
    domain_data = hass.data.get(DATA_KEY)
    if domain_data is None:
        domain_data = OsservaprezziDomainData()
        hass.data[DATA_KEY] = domain_data
    return domain_data


VALIDATED_STATION_TTL = 300


def cache_validated_station(
    hass: HomeAssistant, station_id: str, payload: StationPayload, validated_at: float
) -> None:
    """Hand off fresh validation data to the station's first refresh."""
    remaining = VALIDATED_STATION_TTL - (monotonic() - validated_at)
    if remaining <= 0:
        return
    cache = get_domain_data(hass).validated_stations
    record = (validated_at, payload)
    cache[station_id] = record

    def expire() -> None:
        if cache.get(station_id) is record:
            cache.pop(station_id)

    asyncio.get_running_loop().call_later(remaining, expire)


def take_validated_station(hass: HomeAssistant, station_id: str) -> StationPayload | None:
    """Consume validation data once, leaving normal refreshes on the API path."""
    record = get_domain_data(hass).validated_stations.pop(station_id, None)
    if record is None or monotonic() - record[0] >= VALIDATED_STATION_TTL:
        return None
    return record[1]


@dataclass
class StationRuntimeData:
    """Resources owned by a station subentry."""

    subentry_id: str
    station_id: str
    coordinator: CarburantiDataUpdateCoordinator
    listener: Callable[[], None] | None = None
    coordinator_listener: Callable[[], None] | None = None
    initial_refresh_task: asyncio.Task[None] | None = None
    next_scheduled_refresh: datetime | None = None
    next_refresh: datetime | None = None
    schedule_listener: Callable[[], None] | None = None


@dataclass
class OsservaprezziRuntimeData:
    """Resources owned by a loaded config entry."""

    stations: dict[str, StationRuntimeData]
    hub_device_id: str | None = None


type OsservaprezziConfigEntry = ConfigEntry[OsservaprezziRuntimeData]
