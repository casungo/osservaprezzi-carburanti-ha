from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import mean, median
from typing import Any, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import MATCH_ALL, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.typing import StateType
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
    ATTR_PRICE_IS_STALE,
    ATTR_SERVICE_MODE,
    ATTR_STATION_ADDRESS,
    ATTR_STATION_BRAND,
    ATTR_STATION_NAME,
    ATTR_VALIDITY_DATE,
    CONF_MARKET_SUMMARY_AREAS,
    CONF_MARKET_SUMMARY_ENABLED,
    CONF_MARKET_SUMMARY_EXCLUDE_STALE,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MARKET_SUMMARY_LABELS,
    CONF_MARKET_SUMMARY_ONLY_OPEN,
    CONF_MARKET_SUMMARY_SERVICE_MODE,
    CONF_MARKET_SUMMARY_STATION_TYPE,
    CONF_PRICE_HISTORY_DAYS,
    CONF_PRICE_STALE_HOURS,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_MARKET_SUMMARY_ENABLED,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE,
    DEFAULT_MARKET_SUMMARY_ONLY_OPEN,
    DEFAULT_MARKET_SUMMARY_SERVICE_MODE,
    DEFAULT_PRICE_HISTORY_DAYS,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    EVENT_CHEAPEST_CHANGED,
    HUB_UNIQUE_ID,
    MARKET_SUMMARY_FUELS,
    STATION_SERVICE_KEYS,
    ScheduleChangeType,
    ServiceMode,
)
from .coordinator import CarburantiDataUpdateCoordinator
from .csv_manager import get_shared_csv_manager
from .data_helpers import (
    as_coordinate,
    fuel_display_name,
    fuel_unit,
    market_fuel_slug,
    normalize_service_mode,
    station_detail_url,
    station_display_name,
)
from .discovery import haversine_distance_km, station_type_matches
from .entity import (
    OsservaprezziBaseEntity,
    ScheduleAwareEntity,
    _get_available_service_ids,
    hub_device_info,
)
from .models import ProcessedFuel
from .price_metadata import (
    finite_price,
    parse_price_update,
    price_change_percentage,
    price_history_metadata,
    price_stale_at,
)
from .price_metadata import price_metadata as _price_metadata
from .runtime import OsservaprezziConfigEntry, StationRuntimeData
from .schedule import (
    compute_next_change,
    has_valid_opening_hours,
    is_station_open,
    station_holidays,
)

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


def _station_stale_hours(options: Mapping[str, Any]) -> int:
    return int(options.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS))


def _tracked_fuel_keys(
    fuels: Mapping[str, ProcessedFuel], options: Mapping[str, Any]
) -> Iterator[str]:
    """Yield the fuel keys eligible for station price sensors."""
    tracked_fuels = {
        cleaned.lower()
        for fuel in options.get(CONF_TRACKED_FUELS, [])
        if (cleaned := str(fuel).strip())
    }
    tracked_modes = {
        normalize_service_mode(mode) for mode in options.get(CONF_TRACKED_SERVICE_MODES, [])
    }
    for key in fuels:
        if not isinstance(key, str) or "_" not in key:
            continue
        name, mode = key.rsplit("_", 1)
        if tracked_modes and normalize_service_mode(mode) not in tracked_modes:
            continue
        if not tracked_fuels or tracked_fuels.intersection(
            (name.lower(), fuel_display_name(name).lower())
        ):
            yield key


@dataclass(frozen=True)
class MarketPrice:
    """One station price eligible for the summary."""

    price: float
    station: Mapping[str, Any]
    mode: str
    updated: str | None
    subentry_id: str | None
    opening_hours: list[dict[str, Any]]

    def sort_key(self) -> tuple[float, float, str]:
        """Prefer the newest observation, then a stable station ID."""
        updated = parse_price_update(self.updated)
        return (
            self.price,
            -updated.timestamp() if updated is not None else float("inf"),
            str(self.station.get("id") or ""),
        )


@dataclass(frozen=True)
class MarketFuelSummary:
    """Aggregated prices for one fuel across eligible stations."""

    cheapest: MarketPrice
    average: float
    maximum: float
    station_count: int
    median: float
    second_cheapest: float | None


class MarketSummaryState:
    """Aggregate station prices and discover Market Summary sensors."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinators: list[CarburantiDataUpdateCoordinator],
        entry: OsservaprezziConfigEntry,
        async_add_entities: AddConfigEntryEntitiesCallback,
    ) -> None:
        self.hass = hass
        self.coordinators = coordinators
        self.async_add_entities = async_add_entities
        self.selected_fuels = {
            slug: fuel.strip()
            for fuel in entry.options.get(CONF_MARKET_SUMMARY_FUELS, [])
            if (slug := market_fuel_slug(fuel))
        }
        self.service_mode = entry.options.get(
            CONF_MARKET_SUMMARY_SERVICE_MODE, DEFAULT_MARKET_SUMMARY_SERVICE_MODE
        )
        self.exclude_stale = entry.options.get(
            CONF_MARKET_SUMMARY_EXCLUDE_STALE, DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE
        )
        self.only_open = entry.options.get(
            CONF_MARKET_SUMMARY_ONLY_OPEN, DEFAULT_MARKET_SUMMARY_ONLY_OPEN
        )
        self.station_type = entry.options.get(CONF_MARKET_SUMMARY_STATION_TYPE, "")
        self.areas = frozenset(entry.options.get(CONF_MARKET_SUMMARY_AREAS, ()))
        self.labels = frozenset(entry.options.get(CONF_MARKET_SUMMARY_LABELS, ()))
        self.summaries: dict[str, MarketFuelSummary] = {}
        self.stale_excluded_counts: dict[str, int] = {}
        self.entities: dict[str, tuple[MarketSummarySensor, MarketSummarySensor]] = {}
        self._expiry_listener: Callable[[], None] | None = None
        self._pending_refresh: asyncio.Handle | None = None

    @callback
    def async_stop(self) -> None:
        """Cancel pending refresh and expiry callbacks on unload."""
        if self._pending_refresh is not None:
            self._pending_refresh.cancel()
            self._pending_refresh = None
        self.cancel_expiry()

    @callback
    def cancel_expiry(self) -> None:
        """Cancel the pending price expiry refresh."""
        if self._expiry_listener is not None:
            self._expiry_listener()
            self._expiry_listener = None

    @callback
    def _refresh_at_expiry(self, now: datetime) -> None:
        self._expiry_listener = None
        self.refresh()

    def _market_fuel_and_mode(
        self, key: object, allowed_fuels: Mapping[str, str]
    ) -> tuple[str, str] | None:
        """Resolve a fuel key to a fuel and service mode included in the summary."""
        if not isinstance(key, str) or "_" not in key:
            return None
        name, mode = key.rsplit("_", 1)
        fuel = market_fuel_slug(name)
        if fuel not in allowed_fuels:
            fuel = market_fuel_slug(fuel_display_name(name))
        if fuel not in allowed_fuels:
            return None
        mode = normalize_service_mode(mode)
        if mode not in (ServiceMode.SELF, ServiceMode.SERVED):
            return None
        if self.service_mode != ServiceMode.ANY and mode != self.service_mode:
            return None
        return fuel, mode

    def _collect_station_prices(
        self,
        coordinator: CarburantiDataUpdateCoordinator,
        allowed_fuels: Mapping[str, str],
        discovered: dict[str, str],
        next_expiry: datetime | None,
        now: datetime | None,
    ) -> tuple[dict[str, MarketPrice], datetime | None]:
        """Collect the cheapest eligible price per fuel and track the next expiry."""
        data = coordinator.data or {}
        fuels = data.get("fuels", {})
        if not isinstance(fuels, dict):
            return {}, next_expiry
        station_info = data.get("station_info")
        station = station_info if isinstance(station_info, dict) else {}
        station_options = {
            **getattr(getattr(coordinator, "config_entry", None), "options", {}),
            **getattr(getattr(coordinator, "subentry", None), "data", {}),
        }
        if not station_type_matches(station.get("station_type"), self.station_type):
            return {}, next_expiry
        if self.areas or self.labels:
            device = dr.async_get(self.hass).async_get_device(
                identifiers={(DOMAIN, coordinator.station_id)}
            )
            if device is None or (
                (self.areas and device.area_id not in self.areas)
                or (self.labels and self.labels.isdisjoint(device.labels))
            ):
                return {}, next_expiry
        if now is not None:
            holidays = station_holidays(coordinator.config_entry.options, coordinator.subentry.data)
            change, transition = compute_next_change(data.get("opening_hours", []), now, holidays)
            if transition is None and change == ScheduleChangeType.ALWAYS_OPEN:
                transition = datetime.combine(now.date() + timedelta(days=1), time.min, now.tzinfo)
            if transition is not None and (next_expiry is None or transition < next_expiry):
                next_expiry = transition
            if change not in (ScheduleChangeType.CLOSES_AT, ScheduleChangeType.ALWAYS_OPEN):
                return {}, next_expiry
        stale_hours = _station_stale_hours(station_options)
        station_prices: dict[str, MarketPrice] = {}
        for key, info in fuels.items():
            if (
                not isinstance(info, dict)
                or (fuel_and_mode := self._market_fuel_and_mode(key, allowed_fuels)) is None
            ):
                continue
            fuel, mode = fuel_and_mode
            price = finite_price(info.get("price"))
            if price is None or price <= 0:
                continue
            updated = info.get("last_update")
            discovered.setdefault(fuel, allowed_fuels[fuel])
            if self.exclude_stale:
                metadata = _price_metadata(
                    price=price,
                    previous_price=None,
                    last_update=updated,
                    stale_hours=stale_hours,
                )
                if metadata[ATTR_PRICE_IS_STALE]:
                    self.stale_excluded_counts[fuel] = self.stale_excluded_counts.get(fuel, 0) + 1
                    continue
                expiry = price_stale_at(updated, stale_hours)
                if expiry is not None and (next_expiry is None or expiry < next_expiry):
                    next_expiry = expiry
            current = station_prices.get(fuel)
            candidate = MarketPrice(
                price,
                station,
                mode,
                updated,
                getattr(getattr(coordinator, "subentry", None), "subentry_id", None),
                data.get("opening_hours", []),
            )
            if current is None or candidate.sort_key() < current.sort_key():
                station_prices[fuel] = candidate
        return station_prices, next_expiry

    @callback
    def refresh(self) -> None:
        """Coalesce coordinator updates on the Home Assistant event loop."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        hass_loop: asyncio.AbstractEventLoop | None = getattr(self.hass, "loop", None)
        if loop is hass_loop and hass_loop is not None:
            if self._pending_refresh is None:
                self._pending_refresh = hass_loop.call_soon(self._refresh)
        else:
            self._refresh()

    @callback
    def _refresh(self) -> None:
        """Scan the coordinator payloads once and publish the resulting snapshot."""
        self._pending_refresh = None
        self.cancel_expiry()
        self.stale_excluded_counts.clear()
        next_expiry = None
        allowed_fuels = self.selected_fuels or MARKET_SUMMARY_FUELS
        discovered = dict(self.selected_fuels)
        prices: dict[str, list[MarketPrice]] = {}
        now = dt_util.now() if self.only_open else None
        for coordinator in self.coordinators:
            station_prices, next_expiry = self._collect_station_prices(
                coordinator, allowed_fuels, discovered, next_expiry, now
            )
            for fuel, candidate in station_prices.items():
                prices.setdefault(fuel, []).append(candidate)

        previous = self.summaries
        self.summaries = {}
        now = dt_util.now()
        for fuel, candidates in prices.items():
            ordered = sorted(candidates, key=MarketPrice.sort_key)
            amounts = [candidate.price for candidate in ordered]
            self.summaries[fuel] = MarketFuelSummary(
                cheapest=ordered[0],
                average=round(mean(amounts), 3),
                maximum=amounts[-1],
                station_count=len(amounts),
                median=round(median(amounts), 3),
                second_cheapest=amounts[1] if len(amounts) > 1 else None,
            )
            _, transition = compute_next_change(ordered[0].opening_hours, now)
            if transition is not None and (next_expiry is None or transition < next_expiry):
                next_expiry = transition
        for pair in self.entities.values():
            for entity in pair:
                if entity.hass is not None:
                    entity.async_write_ha_state()

        for fuel in self.summaries.keys() & previous.keys():
            old = previous[fuel].cheapest
            new = self.summaries[fuel].cheapest
            old_id, new_id = old.station.get("id"), new.station.get("id")
            if old_id is not None and new_id is not None and str(old_id) != str(new_id):
                fuel_name = discovered[fuel]
                self.hass.bus.async_fire(
                    EVENT_CHEAPEST_CHANGED,
                    {
                        "fuel": fuel,
                        "unit": fuel_unit(fuel_name),
                        "old_station_id": str(old_id),
                        "old_station_name": station_display_name(old.station, str(old_id)),
                        "old_price": old.price,
                        "new_station_id": str(new_id),
                        "new_station_name": station_display_name(new.station, str(new_id)),
                        "new_price": new.price,
                    },
                )

        new_entities: list[MarketSummarySensor] = []
        for fuel, label in discovered.items():
            if fuel not in self.entities:
                pair = (
                    OsservaprezziCheapestFuelSensor(self, fuel, label),
                    OsservaprezziAverageFuelSensor(self, fuel, label),
                )
                self.entities[fuel] = pair
                new_entities.extend(pair)
        if new_entities:
            self.async_add_entities(new_entities)
        if next_expiry is not None:
            self._expiry_listener = async_track_point_in_utc_time(
                self.hass, self._refresh_at_expiry, dt_util.as_utc(next_expiry)
            )


class MarketSummarySensor(SensorEntity):
    """Base sensor for prices across configured stations."""

    _unrecorded_attributes = frozenset({MATCH_ALL})
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _kind: str
    _attr_suggested_display_precision = 3
    _attr_device_info = hub_device_info()

    def __init__(self, state: MarketSummaryState, fuel_slug: str, fuel_label: str) -> None:
        self._market_state = state
        self._fuel = fuel_slug
        self._attr_native_unit_of_measurement = fuel_unit(fuel_label)
        self._attr_unique_id = f"market_{self._kind}_{fuel_slug}"
        self._attr_translation_key = f"market_{self._kind}"
        self._attr_translation_placeholders = {"fuel": fuel_display_name(fuel_label)}

    @property
    def _summary(self) -> MarketFuelSummary | None:
        return self._market_state.summaries.get(self._fuel)

    @property
    def available(self) -> bool:
        """Return whether at least one station has an eligible price."""
        return self._summary is not None


class OsservaprezziCheapestFuelSensor(MarketSummarySensor):
    """Cheapest price for a fuel across stations."""

    _kind = "cheapest"

    @property
    def native_value(self) -> StateType:
        """Return the lowest price."""
        summary = self._summary
        return round(summary.cheapest.price, 3) if summary else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return information about the cheapest station."""
        summary = self._summary
        if summary is None:
            return {"stations_compared": 0}
        cheapest = summary.cheapest
        raw_id = cheapest.station.get("id")
        return {
            "station_id": str(raw_id) if raw_id is not None else None,
            "station_name": station_display_name(cheapest.station),
            "brand": cheapest.station.get("brand"),
            ATTR_SERVICE_MODE: cheapest.mode,
            "stations_compared": summary.station_count,
            "last_update": cheapest.updated,
            "subentry_id": cheapest.subentry_id,
            ATTR_STATION_ADDRESS: cheapest.station.get("address"),
            ATTR_LATITUDE: cheapest.station.get(ATTR_LATITUDE),
            ATTR_LONGITUDE: cheapest.station.get(ATTR_LONGITUDE),
            "municipality": cheapest.station.get("municipality"),
            "is_open": is_station_open(cheapest.opening_hours, dt_util.now())
            if has_valid_opening_hours({"opening_hours": cheapest.opening_hours})
            else None,
            "osservaprezzi_url": station_detail_url(str(raw_id)) if raw_id is not None else None,
            "second_cheapest_price": summary.second_cheapest,
            "savings_vs_average": round(summary.average - cheapest.price, 3),
        }


class OsservaprezziAverageFuelSensor(MarketSummarySensor):
    """Average price for a fuel across stations."""

    _kind = "average"

    @property
    def native_value(self) -> StateType:
        """Return the average price."""
        summary = self._summary
        return summary.average if summary else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the range and number of stations."""
        summary = self._summary
        attributes: dict[str, Any] = {
            "stations_compared": summary.station_count if summary else 0,
            "stale_excluded_count": self._market_state.stale_excluded_counts.get(self._fuel, 0),
        }
        if summary is not None:
            attributes.update(
                min_price=summary.cheapest.price,
                max_price=summary.maximum,
                median_price=summary.median,
                price_spread=round(summary.maximum - summary.cheapest.price, 3),
            )
        return attributes


class HubCsvSensor(SensorEntity):
    """Base for Hub sensors updated by the station registry."""

    _attr_device_info = hub_device_info()
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        csv_manager = get_shared_csv_manager(self.hass)
        self.async_on_remove(csv_manager.async_add_listener(self.async_write_ha_state))


class HubCsvLastUpdateSensor(HubCsvSensor):
    """Report when the Hub's station registry was last updated."""

    _attr_unique_id = f"{HUB_UNIQUE_ID}_csv_registry_last_update"
    _attr_translation_key = "csv_registry_last_update"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Return the last registry update as a UTC timestamp."""
        last_update = get_shared_csv_manager(self.hass).last_update
        return dt_util.as_utc(last_update) if last_update is not None else None


class HubRegistryStationCountSensor(HubCsvSensor):
    """Report the number of stations in the registry."""

    _attr_entity_registry_enabled_default = False
    _attr_unique_id = f"{HUB_UNIQUE_ID}_registry_station_count"
    _attr_translation_key = "registry_station_count"

    @property
    def native_value(self) -> int:
        """Return the total, including when only registry metadata is loaded."""
        return cast(int, get_shared_csv_manager(self.hass).registry_status()["station_count"])


class HubPriceDiagnosticSensor(SensorEntity):
    """Base for Hub diagnostics updated by station coordinators."""

    _attr_device_info = hub_device_info()
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False

    def __init__(self, entry: OsservaprezziConfigEntry) -> None:
        self._entry = entry

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for station in self._entry.runtime_data.stations.values():
            self.async_on_remove(station.coordinator.async_add_listener(self._refresh))

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()


class HubLastRefreshSensor(HubPriceDiagnosticSensor):
    """Report the last successful live update across monitored stations."""

    _attr_unique_id = f"{HUB_UNIQUE_ID}_last_refresh"
    _attr_translation_key = "last_refresh"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Return the latest live refresh time, ignoring cache fallbacks."""
        return max(
            (
                refreshed
                for station in self._entry.runtime_data.stations.values()
                if (refreshed := station.coordinator.last_live_refresh) is not None
            ),
            default=None,
        )


class HubStalePricesCountSensor(HubPriceDiagnosticSensor):
    """Count monitored fuel prices that have passed their freshness deadline."""

    _attr_unique_id = f"{HUB_UNIQUE_ID}_stale_prices_count"
    _attr_translation_key = "stale_prices_count"
    _attr_native_value = 0

    def __init__(self, entry: OsservaprezziConfigEntry) -> None:
        super().__init__(entry)
        self._expiry_listener: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_expiry)
        self._update_count()

    @callback
    def _cancel_expiry(self) -> None:
        if self._expiry_listener is not None:
            self._expiry_listener()
            self._expiry_listener = None

    @callback
    def _update_count(self) -> None:
        self._cancel_expiry()
        now = dt_util.now()
        count = 0
        next_expiry = None
        for station in self._entry.runtime_data.stations.values():
            coordinator = station.coordinator
            if not coordinator.last_update_success or not coordinator.data:
                continue
            options = {**self._entry.options, **coordinator.subentry.data}
            stale_hours = _station_stale_hours(options)
            fuels = coordinator.data["fuels"]
            for key in _tracked_fuel_keys(fuels, options):
                deadline = price_stale_at(fuels[key].get("last_update"), stale_hours)
                if deadline is None:
                    continue
                if deadline <= now:
                    count += 1
                elif next_expiry is None or deadline < next_expiry:
                    next_expiry = deadline
        self._attr_native_value = count
        if next_expiry is not None:
            self._expiry_listener = async_track_point_in_utc_time(
                self.hass, self._expiry_reached, dt_util.as_utc(next_expiry)
            )

    @callback
    def _refresh(self) -> None:
        self._update_count()
        super()._refresh()

    @callback
    def _expiry_reached(self, now: datetime) -> None:
        self._expiry_listener = None
        self._refresh()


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
        station_options = {**entry.options, **subentry.data}

        @callback
        def _async_discover_entities() -> None:
            data = coordinator.data or {}
            entities: list[SensorEntity] = []
            fuels = data.get("fuels", {})
            if isinstance(fuels, dict):
                entities.extend(
                    OsservaprezziStationSensor(coordinator, subentry, fuel_key)
                    for fuel_key in _tracked_fuel_keys(fuels, station_options)
                    if f"{station_id}_{fuel_key}" not in known_unique_ids
                )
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
        async_add_entities([StationNextRefreshSensor(station)], config_subentry_id=subentry_id)
    if entry.options.get(CONF_MARKET_SUMMARY_ENABLED, DEFAULT_MARKET_SUMMARY_ENABLED):
        market = MarketSummaryState(hass, coordinators, entry, async_add_entities)
        entry.async_on_unload(market.async_stop)
        for coordinator in coordinators:
            entry.async_on_unload(coordinator.async_add_listener(market.refresh))
        market._refresh()

    async_add_entities(
        [
            HubCsvLastUpdateSensor(),
            HubMonitoredStationsSensor(entry),
            HubRegistryStationCountSensor(),
            HubStalePricesCountSensor(entry),
            HubLastRefreshSensor(entry),
        ],
        config_subentry_id=None,
    )


class StationNextRefreshSensor(OsservaprezziBaseEntity, SensorEntity):
    """Report the next refresh armed by the station's cron scheduler."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "next_refresh"
    _attr_should_poll = False

    def __init__(self, station: StationRuntimeData) -> None:
        self._station = station
        super().__init__(station.coordinator, station.coordinator.subentry)
        self._attr_unique_id = f"{self._station_id}_next_refresh"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._station.schedule_listener = self.async_write_ha_state
        self.async_on_remove(self._unsubscribe_schedule)

    @callback
    def _unsubscribe_schedule(self) -> None:
        self._station.schedule_listener = None

    @property
    def available(self) -> bool:
        """Report the schedule even during an API outage."""
        return self._station.next_refresh is not None

    @property
    def native_value(self) -> datetime | None:
        """Return the next scheduled refresh as a UTC timestamp."""
        return self._station.next_refresh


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
            "is_30d_high",
            "history_days",
            "price_delta_pct",
            "avg_7d",
            "vs_avg_7d_pct",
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
        self._history_date: date | None = None
        self._history_metadata: dict[str, Any] = {}

        self._fuel_name, self._service_type = fuel_key.rsplit("_", 1)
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
        if CONF_PRICE_STALE_HOURS in self._subentry.data:
            return int(self._subentry.data[CONF_PRICE_STALE_HOURS])
        hub_options = getattr(getattr(self.coordinator, "config_entry", None), "options", {})
        return _station_stale_hours(hub_options)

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
        return cast(StateType, fuel.get("price"))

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
            "price_delta_pct": price_change_percentage(
                fuel_info.get("price"), fuel_info.get("previous_price")
            ),
        }
        attributes.update(
            _price_metadata(
                price=fuel_info.get("price"),
                previous_price=fuel_info.get("previous_price"),
                last_update=fuel_info.get("last_update"),
                stale_hours=self._stale_hours(),
            )
        )
        today = dt_util.now().date()
        if fuel_info is not self._history_fuel or self._history_date != today:
            options = getattr(getattr(self.coordinator, "config_entry", None), "options", {})
            self._history_metadata = price_history_metadata(
                fuel_info.get("price"),
                fuel_info.get("price_history"),
                int(options.get(CONF_PRICE_HISTORY_DAYS, DEFAULT_PRICE_HISTORY_DAYS)),
                today=today,
            )
            self._history_fuel = fuel_info
            self._history_date = today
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

    def _distance_from_home(self) -> float | None:
        config = getattr(self.coordinator.hass, "config", None)
        home_lat = as_coordinate(getattr(config, "latitude", None), -90, 90)
        home_lon = as_coordinate(getattr(config, "longitude", None), -180, 180)
        station_lat = as_coordinate(self.station_info.get(ATTR_LATITUDE), -90, 90)
        station_lon = as_coordinate(self.station_info.get(ATTR_LONGITUDE), -180, 180)
        if home_lat is None or home_lon is None or station_lat is None or station_lon is None:
            return None
        return round(haversine_distance_km(home_lat, home_lon, station_lat, station_lon), 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes including coordinates for map cards."""
        service_ids = _get_available_service_ids((self.coordinator.data or {}).get("services", []))
        return {
            "distance_from_home_km": self._distance_from_home(),
            "available_services": [
                key for service_id, key in STATION_SERVICE_KEYS.items() if service_id in service_ids
            ],
            "osservaprezzi_url": station_detail_url(self._station_id),
            ATTR_STATION_NAME: station_display_name(self.station_info, self._station_id),
            ATTR_STATION_ADDRESS: self.station_info.get("address"),
            ATTR_STATION_BRAND: self.station_info.get("brand"),
            ATTR_LATITUDE: self.station_info.get(ATTR_LATITUDE),
            ATTR_LONGITUDE: self.station_info.get(ATTR_LONGITUDE),
            "municipality": self.station_info.get("municipality"),
            "province": self.station_info.get("province"),
            "station_type": self.station_info.get("station_type"),
            "operator": self.station_info.get("operator"),
            "coordinate_source": self.station_info.get("coordinate_source"),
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

    _unrecorded_attributes = frozenset({"change_type"})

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
