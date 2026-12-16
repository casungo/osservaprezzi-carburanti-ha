from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util.hass_dict import HassDict, HassKey

from .const import DOMAIN

if TYPE_CHECKING:
    from .api import _RequestLimit
    from .coordinator import CarburantiDataUpdateCoordinator
    from .csv_manager import CSVStationManager


@dataclass
class OsservaprezziDomainData:
    """Resources shared across config entries."""

    csv_manager: CSVStationManager | None = None
    csv_update_listener: Callable[[], None] | None = None
    api_request_limit: _RequestLimit | None = None
    services_registered: tuple[str, ...] = ()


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
