from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.event import EventEntity
from homeassistant.core import Event, HomeAssistant, callback

from .const import EVENT_PRICE_CHANGED, PriceDirection
from .entity import OsservaprezziBaseEntity

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import CarburantiDataUpdateCoordinator
    from .runtime import OsservaprezziConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up price change events for each station."""
    for subentry_id, station in entry.runtime_data.stations.items():
        coordinator = station.coordinator
        async_add_entities(
            [StationPriceChangeEventEntity(coordinator, coordinator.subentry)],
            config_subentry_id=subentry_id,
        )


class StationPriceChangeEventEntity(OsservaprezziBaseEntity, EventEntity):
    """Expose price changes for one station."""

    _attr_has_entity_name = True
    _attr_translation_key = "price_changed"

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the station event entity."""
        super().__init__(coordinator, subentry)
        self._attr_unique_id = f"{self._station_id}_price_changed"
        self._attr_event_types = ["price_up", "price_down"]

    @property
    def available(self) -> bool:
        """Require a station payload and follow coordinator availability on recovery."""
        return super().available and self.coordinator.data is not None

    async def async_added_to_hass(self) -> None:
        """Listen for price changes until the entity is removed."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_PRICE_CHANGED, self._async_price_changed)
        )

    @callback
    def _async_price_changed(self, event: Event) -> None:
        """Update the entity when a price changes at its station."""
        if event.data.get("subentry_id") != self._subentry.subentry_id:
            return
        event_type = (
            "price_up" if event.data.get("direction") == PriceDirection.UP else "price_down"
        )
        public_attributes = (
            "station_id",
            "station_name",
            "fuel",
            "fuel_key",
            "fuel_name",
            "service_mode",
            "old_price",
            "new_price",
            "delta",
            "is_30d_low",
            "vs_avg_30d_pct",
            "unit",
        )
        event_attributes = {key: event.data[key] for key in public_attributes if key in event.data}
        # A recovering coordinator can emit a change before publishing availability.
        # Keep the event so its next state write publishes that change after recovery.
        self._trigger_event(event_type, event_attributes)
        self.async_write_ha_state()
