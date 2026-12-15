"""Aggregate fresh station prices and expose the Market Summary sensors."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_PRICE_IS_STALE,
    ATTR_SERVICE_MODE,
    CONF_MARKET_SUMMARY_EXCLUDE_STALE,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MARKET_SUMMARY_SERVICE_MODE,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE,
    DEFAULT_MARKET_SUMMARY_SERVICE_MODE,
    MARKET_SUMMARY_FUELS,
    ServiceMode,
)
from .data_helpers import (
    fuel_display_name,
    fuel_unit,
    market_fuel_slug,
    parse_fuel_key,
    station_display_name,
)
from .entity import (
    hub_device_info,
)
from .options_helpers import effective_station_options
from .price_metadata import finite_price, price_stale_at
from .price_metadata import price_metadata as _price_metadata

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.typing import StateType

    from .coordinator import CarburantiDataUpdateCoordinator
    from .runtime import OsservaprezziConfigEntry


@dataclass(frozen=True)
class MarketPrice:
    """One station price eligible for the summary."""

    price: float
    station: Mapping[str, Any]
    mode: str
    updated: str | None


@dataclass(frozen=True)
class MarketFuelSummary:
    """Aggregated prices for one fuel across eligible stations."""

    cheapest: MarketPrice
    average: float
    maximum: float
    station_count: int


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
        self.summaries: dict[str, MarketFuelSummary] = {}
        self.entities: dict[str, tuple[MarketSummarySensor, MarketSummarySensor]] = {}
        self._expiry_listener: Callable[[], None] | None = None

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
        name, mode = parse_fuel_key(key)
        fuel = market_fuel_slug(name)
        if fuel not in allowed_fuels:
            fuel = market_fuel_slug(fuel_display_name(name))
        if fuel not in allowed_fuels:
            return None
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
    ) -> tuple[dict[str, MarketPrice], datetime | None]:
        """Collect the cheapest eligible price per fuel and track the next expiry."""
        data = coordinator.data or {}
        fuels = data.get("fuels", {})
        if not isinstance(fuels, dict):
            return {}, next_expiry
        station_info = data.get("station_info")
        station = station_info if isinstance(station_info, dict) else {}
        station_options = effective_station_options(
            getattr(coordinator, "config_entry", None), getattr(coordinator, "subentry", None)
        )
        stale_hours = int(station_options.stale_hours)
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
                    continue
                expiry = price_stale_at(updated, stale_hours)
                if expiry is not None and (next_expiry is None or expiry < next_expiry):
                    next_expiry = expiry
            current = station_prices.get(fuel)
            if current is None or price < current.price:
                station_prices[fuel] = MarketPrice(price, station, mode, updated)
        return station_prices, next_expiry

    @callback
    def refresh(self) -> None:
        """Scan the coordinator payloads once and publish the resulting snapshot."""
        self.cancel_expiry()
        next_expiry = None
        allowed_fuels = self.selected_fuels or MARKET_SUMMARY_FUELS
        discovered = dict(self.selected_fuels)
        prices: dict[str, list[MarketPrice]] = {}
        for coordinator in self.coordinators:
            station_prices, next_expiry = self._collect_station_prices(
                coordinator, allowed_fuels, discovered, next_expiry
            )
            for fuel, candidate in station_prices.items():
                prices.setdefault(fuel, []).append(candidate)

        self.summaries = {
            fuel: MarketFuelSummary(
                min(candidates, key=lambda item: item.price),
                round(mean(item.price for item in candidates), 3),
                max(item.price for item in candidates),
                len(candidates),
            )
            for fuel, candidates in prices.items()
        }
        for pair in self.entities.values():
            for entity in pair:
                if entity.hass is not None:
                    entity.async_write_ha_state()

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
        if summary is None:
            return {"stations_compared": 0}
        return {
            "stations_compared": summary.station_count,
            "min_price": summary.cheapest.price,
            "max_price": summary.maximum,
        }
