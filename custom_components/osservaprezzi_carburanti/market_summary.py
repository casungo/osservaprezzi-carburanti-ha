"""Aggregate station prices across monitored stations for Market Summary sensors."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from statistics import mean, median
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import MATCH_ALL
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    ATTR_PRICE_IS_STALE,
    ATTR_SERVICE_MODE,
    ATTR_STATION_ADDRESS,
    CONF_MARKET_SUMMARY_AREAS,
    CONF_MARKET_SUMMARY_EXCLUDE_STALE,
    CONF_MARKET_SUMMARY_EXCLUDE_SUSPECT,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MARKET_SUMMARY_LABELS,
    CONF_MARKET_SUMMARY_ONLY_OPEN,
    CONF_MARKET_SUMMARY_SERVICE_MODE,
    CONF_MARKET_SUMMARY_STATION_TYPE,
    CONF_PRICE_STALE_HOURS,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_SUSPECT,
    DEFAULT_MARKET_SUMMARY_ONLY_OPEN,
    DEFAULT_MARKET_SUMMARY_SERVICE_MODE,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    EVENT_CHEAPEST_CHANGED,
    MARKET_SUMMARY_FUELS,
    ScheduleChangeType,
    ServiceMode,
)
from .data_helpers import (
    fuel_display_name,
    fuel_unit,
    is_suspect_price,
    market_fuel_slug,
    normalize_service_mode,
    station_detail_url,
    station_display_name,
)
from .discovery import station_type_matches
from .entity import hub_device_info
from .price_metadata import (
    finite_price,
    parse_price_update,
    price_stale_at,
)
from .price_metadata import price_metadata as _price_metadata
from .schedule import (
    compute_next_change,
    has_valid_opening_hours,
    is_self_service_h24_for_date,
    is_station_open,
    station_holidays,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.typing import StateType

    from .coordinator import CarburantiDataUpdateCoordinator
    from .runtime import OsservaprezziConfigEntry


def _station_stale_hours(options: Mapping[str, Any]) -> int:
    return int(options.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS))


@dataclass(frozen=True)
class MarketPrice:
    """One station price eligible for the summary."""

    price: float
    station: Mapping[str, Any]
    mode: str
    updated: str | None
    subentry_id: str | None
    opening_hours: list[dict[str, Any]]
    custom_holidays: frozenset[str] = frozenset()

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
        self.exclude_suspect = entry.options.get(
            CONF_MARKET_SUMMARY_EXCLUDE_SUSPECT, DEFAULT_MARKET_SUMMARY_EXCLUDE_SUSPECT
        )
        self.only_open = entry.options.get(
            CONF_MARKET_SUMMARY_ONLY_OPEN, DEFAULT_MARKET_SUMMARY_ONLY_OPEN
        )
        self.station_type = entry.options.get(CONF_MARKET_SUMMARY_STATION_TYPE, "")
        self.areas = frozenset(entry.options.get(CONF_MARKET_SUMMARY_AREAS, ()))
        self.labels = frozenset(entry.options.get(CONF_MARKET_SUMMARY_LABELS, ()))
        self.summaries: dict[str, MarketFuelSummary] = {}
        self.stale_excluded_counts: dict[str, int] = {}
        self.suspect_excluded_counts: dict[str, int] = {}
        self.entities: dict[str, tuple[MarketSummarySensor, MarketSummarySensor]] = {}
        self._expiry_listener: Callable[[], None] | None = None
        self._pending_refresh: asyncio.Handle | None = None

    @callback
    def async_stop(self) -> None:
        """Cancel pending refresh and expiry callbacks and release references on unload."""
        if self._pending_refresh is not None:
            self._pending_refresh.cancel()
            self._pending_refresh = None
        self.cancel_expiry()
        self.entities.clear()
        self.coordinators.clear()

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

    def _station_included(
        self,
        coordinator: CarburantiDataUpdateCoordinator,
        station: Mapping[str, Any],
        opening_hours: list[dict[str, Any]],
        holidays: frozenset[str],
        next_expiry: datetime | None,
        now: datetime | None,
    ) -> tuple[bool, bool, datetime | None]:
        """Apply station-level filters and return (included, self_only_open, next_expiry)."""
        if not station_type_matches(station.get("station_type"), self.station_type):
            return False, False, next_expiry
        if self.areas or self.labels:
            device = dr.async_get(self.hass).async_get_device(
                identifiers={(DOMAIN, coordinator.station_id)}
            )
            if device is None or (
                (self.areas and device.area_id not in self.areas)
                or (self.labels and self.labels.isdisjoint(device.labels))
            ):
                return False, False, next_expiry
        if now is not None:
            change, transition = compute_next_change(opening_hours, now, holidays)
            next_midnight = datetime.combine(now.date() + timedelta(days=1), time.min, now.tzinfo)
            if transition is None and change == ScheduleChangeType.ALWAYS_OPEN:
                transition = next_midnight
            if transition is not None and (next_expiry is None or transition < next_expiry):
                next_expiry = transition
            if change not in (ScheduleChangeType.CLOSES_AT, ScheduleChangeType.ALWAYS_OPEN):
                if self.service_mode != ServiceMode.SERVED and is_self_service_h24_for_date(
                    opening_hours, now.date(), holidays
                ):
                    if next_expiry is None or next_midnight < next_expiry:
                        next_expiry = next_midnight
                    return True, True, next_expiry
                return False, False, next_expiry
        return True, False, next_expiry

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
        hub_options = getattr(getattr(coordinator, "config_entry", None), "options", {})
        subentry_data = getattr(getattr(coordinator, "subentry", None), "data", {})
        holidays = station_holidays(hub_options, subentry_data)
        opening_hours = data.get("opening_hours", [])
        included, self_only_open, next_expiry = self._station_included(
            coordinator, station, opening_hours, holidays, next_expiry, now
        )
        if not included:
            return {}, next_expiry
        station_options = {**hub_options, **subentry_data}
        stale_hours = _station_stale_hours(station_options)
        station_prices: dict[str, MarketPrice] = {}
        for key, info in fuels.items():
            if (
                not isinstance(info, dict)
                or (fuel_and_mode := self._market_fuel_and_mode(key, allowed_fuels)) is None
            ):
                continue
            fuel, mode = fuel_and_mode
            if self_only_open and mode != ServiceMode.SELF:
                continue
            price = finite_price(info.get("price"))
            if price is None or price <= 0:
                continue
            updated = info.get("last_update")
            discovered.setdefault(fuel, allowed_fuels[fuel])
            if self.exclude_suspect and is_suspect_price(price, allowed_fuels[fuel]):
                self.suspect_excluded_counts[fuel] = self.suspect_excluded_counts.get(fuel, 0) + 1
                continue
            if self.exclude_stale:
                metadata = _price_metadata(
                    price=price,
                    previous_price=None,
                    last_update=updated,
                    stale_hours=stale_hours,
                    fuel_name=allowed_fuels[fuel],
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
                opening_hours,
                holidays,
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

    def _fire_cheapest_changed(
        self,
        previous: Mapping[str, MarketFuelSummary],
        discovered: Mapping[str, str],
    ) -> None:
        """Notify listeners when the cheapest station changes for a fuel."""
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

    @callback
    def _refresh(self) -> None:
        """Scan the coordinator payloads once and publish the resulting snapshot."""
        self._pending_refresh = None
        self.cancel_expiry()
        self.stale_excluded_counts.clear()
        self.suspect_excluded_counts.clear()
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
            _, transition = compute_next_change(
                ordered[0].opening_hours, now, ordered[0].custom_holidays
            )
            if transition is not None and (next_expiry is None or transition < next_expiry):
                next_expiry = transition
        for pair in self.entities.values():
            for entity in pair:
                if entity.hass is not None:
                    entity.async_write_ha_state()

        self._fire_cheapest_changed(previous, discovered)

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
            "is_open": is_station_open(
                cheapest.opening_hours, dt_util.now(), cheapest.custom_holidays
            )
            if has_valid_opening_hours({"opening_hours": cheapest.opening_hours})
            else None,
            "osservaprezzi_url": station_detail_url(str(raw_id)) if raw_id is not None else None,
            "second_cheapest_price": summary.second_cheapest,
            "savings_vs_average": round(summary.average - round(cheapest.price, 3), 3),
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
