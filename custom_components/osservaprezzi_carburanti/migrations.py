"""Migrate legacy station entries, registries and cached prices to the hub."""

from __future__ import annotations

import inspect
import logging
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import (
    CONF_CRON_EXPRESSION,
    CONF_MIGRATED_TO_HUB,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_CRON_EXPRESSION,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    HUB_UNIQUE_ID,
    LEGACY_MARKET_SUMMARY_DEVICE_ID,
    SUBENTRY_TYPE_STATION,
)
from .data_helpers import (
    normalize_service_mode,
)
from .entity import hub_device_kwargs

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .runtime import (
        OsservaprezziConfigEntry,
    )

_LOGGER = logging.getLogger(__name__)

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


async def async_migrate_entry(
    hass: HomeAssistant, config_entry: OsservaprezziConfigEntry, *, store: type[Store[Any]] = Store
) -> bool:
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
    await _async_migrate_v2_to_v3(hass, config_entry, station_id, store)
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
    hass: HomeAssistant,
    config_entry: OsservaprezziConfigEntry,
    station_id: str,
    store: type[Store[Any]],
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
    await _async_migrate_station_cache(hass, config_entry, subentry, station_id, store)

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
        (
            item
            for item in entry_devices
            if (DOMAIN, LEGACY_MARKET_SUMMARY_DEVICE_ID) in item.identifiers
        ),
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
    subentry: ConfigSubentry,
    station_id: str,
    store: type[Store[Any]],
) -> None:
    """Transfer the legacy payload to subentry storage when needed."""
    old_store: Store[Any] = store(hass, 1, f"{DOMAIN}.{config_entry.entry_id}.data")
    station_store: Store[Any] = store(hass, 1, f"{DOMAIN}.{subentry.subentry_id}.data")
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
