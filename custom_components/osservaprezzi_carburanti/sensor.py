from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import MATCH_ALL, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_FUEL_TYPE_NAME,
    ATTR_LAST_UPDATE,
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    ATTR_PREVIOUS_PRICE,
    ATTR_PRICE_CHANGED_AT,
    ATTR_PRICE_DELTA,
    ATTR_PRICE_DIRECTION,
    ATTR_SERVICE_MODE,
    ATTR_STATION_ADDRESS,
    ATTR_STATION_BRAND,
    ATTR_STATION_NAME,
    ATTR_VALIDITY_DATE,
    CONF_MARKET_SUMMARY_ENABLED,
    DEFAULT_MARKET_SUMMARY_ENABLED,
    HUB_UNIQUE_ID,
    ScheduleChangeType,
    ServiceMode,
)
from .csv_manager import get_shared_csv_manager
from .data_helpers import (
    fuel_display_name,
    fuel_unit,
    is_fuel_tracked,
    parse_fuel_key,
    station_display_name,
)
from .entity import (
    OsservaprezziBaseEntity,
    ScheduleAwareEntity,
    hub_device_info,
)
from .market_summary import MarketFuelSummary as MarketFuelSummary
from .market_summary import MarketPrice as MarketPrice
from .market_summary import MarketSummarySensor as MarketSummarySensor
from .market_summary import MarketSummaryState
from .market_summary import OsservaprezziAverageFuelSensor as OsservaprezziAverageFuelSensor
from .market_summary import OsservaprezziCheapestFuelSensor as OsservaprezziCheapestFuelSensor
from .options_helpers import effective_station_options
from .price_metadata import price_history_metadata, price_stale_at
from .price_metadata import price_metadata as _price_metadata
from .schedule import has_valid_opening_hours

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.typing import StateType

    from .coordinator import CarburantiDataUpdateCoordinator
    from .models import ProcessedFuel
    from .runtime import OsservaprezziConfigEntry

PARALLEL_UPDATES = 0

INFO_SENSOR_DESCRIPTORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="company",
        translation_key="station_company",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key="phoneNumber",
        translation_key="station_phone",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key="email",
        translation_key="station_email",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key="website",
        translation_key="station_website",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)


def _fuel_icon_category(fuel_name: str) -> str:
    """Return the icon category for the fuel type."""
    fuel_name = fuel_name.lower()
    if "benzina" in fuel_name:
        return "petrol"
    if any(name in fuel_name for name in ("gasolio", "diesel", "hvo")):
        return "diesel"
    if "gpl" in fuel_name:
        return "lpg"
    if any(name in fuel_name for name in ("metano", "gnl", "lng", "cng", "l-gnc")):
        return "methane"
    return "other"


class HubCsvLastUpdateSensor(SensorEntity):
    """Report when the Hub's station registry was last updated."""

    _attr_device_info = hub_device_info()
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_unique_id = f"{HUB_UNIQUE_ID}_csv_registry_last_update"
    _attr_translation_key = "csv_registry_last_update"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_should_poll = False

    async def async_added_to_hass(self) -> None:
        """Track registry timestamp updates until the sensor is removed."""
        await super().async_added_to_hass()
        csv_manager = get_shared_csv_manager(self.hass)
        self.async_on_remove(csv_manager.async_add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> datetime | None:
        """Return the last registry update as a UTC timestamp."""
        last_update = get_shared_csv_manager(self.hass).last_update
        return dt_util.as_utc(last_update) if last_update is not None else None


class HubMonitoredStationsSensor(SensorEntity):
    """Report the number of monitored station subentries."""

    _attr_device_info = hub_device_info()
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_unique_id = f"{HUB_UNIQUE_ID}_monitored_stations"
    _attr_translation_key = "monitored_stations"
    _attr_should_poll = False

    def __init__(self, entry: OsservaprezziConfigEntry) -> None:
        """Initialize the sensor with the Hub config entry."""
        self._entry = entry

    @property
    def native_value(self) -> int:
        """Return the station count, refreshed when subentry changes reload the Hub."""
        return len(self._entry.runtime_data.stations)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OsservaprezziConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up station sensors and hub-wide market summaries."""

    def setup_station(subentry_id: str, coordinator: CarburantiDataUpdateCoordinator) -> None:
        subentry = coordinator.subentry
        station_id = coordinator.station_id
        known_unique_ids: set[str] = set()
        station_options = effective_station_options(entry, subentry)
        tracked_fuels, tracked_service_modes = station_options.fuel_filters()

        @callback
        def _async_discover_entities() -> None:
            data = coordinator.data or {}
            entities: list[SensorEntity] = []
            fuels = data.get("fuels", {})
            if isinstance(fuels, dict):
                for fuel_key in fuels:
                    if not isinstance(fuel_key, str) or "_" not in fuel_key:
                        continue
                    if f"{station_id}_{fuel_key}" in known_unique_ids:
                        continue
                    fuel_name, service_mode = parse_fuel_key(fuel_key)
                    if not is_fuel_tracked(
                        fuel_name, service_mode, tracked_fuels, tracked_service_modes
                    ):
                        continue
                    entities.append(OsservaprezziStationSensor(coordinator, subentry, fuel_key))
            station_info = data.get("station_info", {})
            if isinstance(station_info, dict):
                for description in INFO_SENSOR_DESCRIPTORS:
                    info_key = description.key
                    if (
                        station_info.get(info_key)
                        and f"{station_id}_{info_key}" not in known_unique_ids
                    ):
                        entities.append(StationInfoSensor(coordinator, subentry, description))
            if f"{station_id}_location" not in known_unique_ids:
                entities.append(StationLocationSensor(coordinator, subentry))
            if (
                has_valid_opening_hours(data)
                and f"{station_id}_next_change" not in known_unique_ids
            ):
                entities.append(StationNextChangeSensor(coordinator, subentry))
            if not entities:
                return
            known_unique_ids.update(
                entity._attr_unique_id for entity in entities if entity._attr_unique_id is not None
            )
            async_add_entities(entities, update_before_add=False, config_subentry_id=subentry_id)

        _async_discover_entities()
        entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))

    coordinators = []
    for subentry_id, station in entry.runtime_data.stations.items():
        coordinators.append(station.coordinator)
        setup_station(subentry_id, station.coordinator)
    if entry.options.get(CONF_MARKET_SUMMARY_ENABLED, DEFAULT_MARKET_SUMMARY_ENABLED):
        market = MarketSummaryState(hass, coordinators, entry, async_add_entities)
        entry.async_on_unload(market.cancel_expiry)
        for coordinator in coordinators:
            entry.async_on_unload(coordinator.async_add_listener(market.refresh))
        market.refresh()

    async_add_entities(
        [HubCsvLastUpdateSensor(), HubMonitoredStationsSensor(entry)],
        config_subentry_id=None,
    )


class OsservaprezziStationSensor(OsservaprezziBaseEntity, SensorEntity):
    """Representation of a single fuel price for a specific station."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset(
        {
            "min_30d",
            "max_30d",
            "avg_30d",
            "vs_avg_30d_pct",
            "is_30d_low",
            ATTR_FUEL_TYPE_NAME,
            ATTR_SERVICE_MODE,
            ATTR_STATION_NAME,
            ATTR_STATION_ADDRESS,
            ATTR_STATION_BRAND,
            ATTR_VALIDITY_DATE,
            ATTR_PREVIOUS_PRICE,
            ATTR_PRICE_CHANGED_AT,
            ATTR_PRICE_DELTA,
            ATTR_PRICE_DIRECTION,
        }
    )
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: CarburantiDataUpdateCoordinator,
        subentry: ConfigSubentry,
        fuel_key: str,
    ) -> None:
        """Initialize the station fuel sensor."""
        super().__init__(coordinator, subentry)
        self._stale_listener: Callable[[], None] | None = None
        self._fuel_key = fuel_key
        self._history_fuel: ProcessedFuel | None = None
        self._history_metadata: dict[str, Any] = {}

        self._fuel_name, self._service_type = parse_fuel_key(fuel_key)
        self._fuel_display_name = fuel_display_name(self._fuel_name)
        self._attr_native_unit_of_measurement = fuel_unit(self._fuel_name)
        self._is_self_service = self._service_type == ServiceMode.SELF
        category = _fuel_icon_category(self._fuel_name)
        mode = "self" if self._is_self_service else "served"
        self._attr_translation_key = f"fuel_price_{category}_{mode}"
        self._attr_translation_placeholders = {"fuel": self._fuel_display_name}
        self._attr_unique_id = f"{self._station_id}_{fuel_key}"
        self._attr_suggested_display_precision = 3

    def _stale_hours(self) -> int:
        """Return the effective staleness threshold for this station."""
        return int(
            effective_station_options(
                getattr(self.coordinator, "config_entry", None), self._subentry
            ).stale_hours
        )

    def _stale_at(self) -> datetime | None:
        """Return the staleness deadline for the current price."""
        fuel: Any = (self.coordinator.data or {}).get("fuels", {}).get(self._fuel_key, {})
        return price_stale_at(fuel.get("last_update"), self._stale_hours())

    @callback
    def _schedule_stale(self) -> None:
        if self._stale_listener:
            self._stale_listener()
            self._stale_listener = None
        deadline = self._stale_at()
        if deadline is not None and deadline > dt_util.utcnow():
            self._stale_listener = async_track_point_in_utc_time(
                self.hass, self._stale_tick, dt_util.as_utc(deadline)
            )

    @callback
    def _stale_tick(self, now: datetime) -> None:
        self._stale_listener = None
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._schedule_stale()

    async def async_will_remove_from_hass(self) -> None:
        if self._stale_listener:
            self._stale_listener()
            self._stale_listener = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._schedule_stale()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> StateType:
        """Return the sensor state."""
        if not self.coordinator.data:
            return None
        fuel: Any = self.coordinator.data["fuels"].get(self._fuel_key, {})
        return cast("StateType", fuel.get("price"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return fuel-specific state attributes."""
        if not self.coordinator.data:
            return {}

        fuel_info = self.coordinator.data.get("fuels", {}).get(self._fuel_key)
        if not fuel_info:
            return {}

        attributes = {
            ATTR_FUEL_TYPE_NAME: self._fuel_display_name,
            ATTR_SERVICE_MODE: ServiceMode.SELF if self._is_self_service else ServiceMode.SERVED,
            ATTR_LAST_UPDATE: fuel_info.get("last_update"),
            ATTR_VALIDITY_DATE: fuel_info.get("validity_date"),
            ATTR_STATION_NAME: station_display_name(self.station_info, self._station_id),
            ATTR_STATION_ADDRESS: self.station_info.get("address"),
            ATTR_STATION_BRAND: self.station_info.get("brand"),
            ATTR_PREVIOUS_PRICE: fuel_info.get("previous_price"),
            ATTR_PRICE_CHANGED_AT: fuel_info.get("price_changed_at"),
        }
        attributes.update(
            _price_metadata(
                price=fuel_info.get("price"),
                previous_price=fuel_info.get("previous_price"),
                last_update=fuel_info.get("last_update"),
                stale_hours=self._stale_hours(),
            )
        )
        if fuel_info is not self._history_fuel:
            self._history_metadata = price_history_metadata(
                fuel_info.get("price"), fuel_info.get("price_history")
            )
            self._history_fuel = fuel_info
        attributes.update(self._history_metadata)
        return attributes

    @property
    def available(self) -> bool:
        """Return whether this fuel is available from the coordinator."""
        return bool(
            super().available
            and self.coordinator.data
            and self._fuel_key in self.coordinator.data.get("fuels", {})
        )


class StationInfoSensor(OsservaprezziBaseEntity, SensorEntity):
    """Representation of a sensor for station information."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CarburantiDataUpdateCoordinator,
        subentry: ConfigSubentry,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize the info sensor."""
        super().__init__(coordinator, subentry)
        self.entity_description = description
        self._info_key = description.key
        self._attr_unique_id = f"{self._station_id}_{description.key}"

    @property
    def native_value(self) -> StateType:
        """Return the station info value."""
        return self.station_info.get(self._info_key)


class StationLocationSensor(OsservaprezziBaseEntity, SensorEntity):
    """Representation of a sensor for station location."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize location sensor."""
        super().__init__(coordinator, subentry)
        self._attr_translation_key = "location"
        self._attr_unique_id = f"{self._station_id}_location"

    @property
    def native_value(self) -> StateType:
        """Return the station address for map cards and diagnostics."""
        return self.station_info.get("address") or station_display_name(
            self.station_info, self._station_id
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes including coordinates for map cards."""
        station = self.station_info
        return {
            ATTR_STATION_NAME: station_display_name(station, self._station_id),
            ATTR_STATION_ADDRESS: station.get("address"),
            ATTR_STATION_BRAND: station.get("brand"),
            **{
                key: station.get(key)
                for key in (
                    ATTR_LATITUDE,
                    ATTR_LONGITUDE,
                    "municipality",
                    "province",
                    "station_type",
                    "operator",
                    "coordinate_source",
                )
            },
        }

    @property
    def available(self) -> bool:
        """Return True if coordinates are available."""
        return (
            super().available
            and self.station_info.get(ATTR_LATITUDE) is not None
            and self.station_info.get(ATTR_LONGITUDE) is not None
        )


class StationNextChangeSensor(ScheduleAwareEntity, SensorEntity):
    """Sensor indicating when the station will next open or close."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, coordinator: CarburantiDataUpdateCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the next-change sensor."""
        super().__init__(coordinator, subentry)
        self._attr_translation_key = "next_change"
        self._attr_unique_id = f"{self._station_id}_next_change"
        self._next_change: tuple[ScheduleChangeType, datetime | None] = (
            ScheduleChangeType.NO_SCHEDULE,
            None,
        )
        self._next_change_now: datetime | None = None

    async def async_added_to_hass(self) -> None:
        """Prime the cached schedule result after Home Assistant attaches the entity."""
        self._refresh_next_change()
        await super().async_added_to_hass()

    @callback
    def _next_transition_time(self, now: datetime | None = None) -> datetime | None:
        """Reuse the cached next transition datetime instead of recomputing."""
        return self._next_change[1]

    @callback
    def _handle_coordinator_update(self) -> None:
        """Recompute the schedule result once for each coordinator update."""
        self._refresh_next_change()
        super()._handle_coordinator_update()

    @callback
    def _handle_time_tick(self, now: datetime) -> None:
        """Recompute the schedule result once for each clock tick."""
        self._refresh_next_change(dt_util.as_local(now))
        super()._handle_time_tick(now)

    def _refresh_next_change(self, now: datetime | None = None) -> None:
        """Cache the next schedule transition used by all entity properties."""
        self._next_change_now = now or dt_util.now()
        self._next_change = self._compute_next_change(self._next_change_now)

    @property
    def native_value(self) -> datetime | None:
        """Return the next change description."""
        _, change_time = self._next_change
        return dt_util.as_utc(change_time) if change_time is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional state attributes."""
        change_type, _ = self._next_change
        return {"change_type": change_type}

    @property
    def available(self) -> bool:
        """Return True if schedule data is available."""
        return bool(super().available and has_valid_opening_hours(self.coordinator.data))
