from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry

from .const import CSV_REGISTRY_STALE_ISSUE, DOMAIN, HUB_UNIQUE_ID
from .csv_manager import get_shared_csv_manager
from .entity import OsservaprezziBaseEntity, hub_device_info
from .services import async_refresh_coordinators

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import CarburantiDataUpdateCoordinator
    from .runtime import OsservaprezziConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add Hub actions and a refresh button for each station."""
    async_add_entities(
        [HubRefreshAllButton(entry), HubUpdateCsvButton()],
        config_subentry_id=None,
    )
    for subentry_id, station in entry.runtime_data.stations.items():
        coordinator = station.coordinator
        async_add_entities(
            [StationRefreshButton(coordinator, coordinator.subentry)],
            config_subentry_id=subentry_id,
        )


class StationRefreshButton(OsservaprezziBaseEntity, ButtonEntity):
    """Refresh one station through its existing coordinator."""

    _attr_has_entity_name = True
    _attr_translation_key = "refresh_prices"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the station refresh action."""
        super().__init__(coordinator, subentry)
        self._attr_unique_id = f"{self._station_id}_refresh_prices"

    @property
    def available(self) -> bool:
        """Allow retrying even when the last station refresh failed."""
        return True

    async def async_press(self) -> None:
        """Request a station refresh and report an unsuccessful update."""
        await self.coordinator.async_request_manual_refresh()
        if not self.coordinator.last_update_success or self.coordinator.last_refresh_from_cache:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="refresh_failed")


class HubRefreshAllButton(ButtonEntity):
    """Refresh prices for all stations monitored by the Hub."""

    _attr_device_info = hub_device_info()
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_unique_id = f"{HUB_UNIQUE_ID}_refresh_all_prices"
    _attr_translation_key = "refresh_all_prices"

    def __init__(self, entry: OsservaprezziConfigEntry) -> None:
        """Initialize the button with the Hub config entry."""
        self._entry = entry

    async def async_press(self) -> None:
        """Refresh every monitored station, reporting the number of failures."""
        await async_refresh_coordinators(
            self.hass,
            [
                (subentry_id, station.coordinator)
                for subentry_id, station in self._entry.runtime_data.stations.items()
            ],
            "Price refresh",
        )


class HubUpdateCsvButton(ButtonEntity):
    """Force an update of the Hub's station registry."""

    _attr_device_info = hub_device_info()
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_unique_id = f"{HUB_UNIQUE_ID}_update_station_registry"
    _attr_translation_key = "update_station_registry"

    async def async_press(self) -> None:
        """Update the registry and report an unsuccessful update."""
        try:
            success = await get_shared_csv_manager(self.hass).async_update_csv_data(
                force_update=True
            )
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cache_update_failed"
            ) from err
        if not success:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cache_update_failed"
            )
        issue_registry.async_delete_issue(self.hass, DOMAIN, CSV_REGISTRY_STALE_ISSUE)
