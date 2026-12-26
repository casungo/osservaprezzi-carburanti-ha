from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta, tzinfo
from random import uniform
from typing import TYPE_CHECKING, Any, cast

import aiohttp

from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    INTERACTIVE_MAX_WAIT_SECONDS,
    STATION_NOT_FOUND_STATUSES,
    fetch_station_data,
    parse_retry_after_seconds,
)
from .const import (
    CONF_PRICE_HISTORY_DAYS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_PRICE_HISTORY_DAYS,
    DOMAIN,
    EVENT_PRICE_CHANGED,
    PriceDirection,
    ServiceMode,
)
from .data_helpers import (
    clean_text,
    fuel_display_name,
    fuel_unit,
    is_suspect_price,
    normalize_brand,
    normalize_service_mode,
    parse_coordinate,
)
from .models import (
    FuelPayload,
    ProcessedFuel,
    ProcessedPayload,
    ProcessedStationInfo,
    StationPayload,
)
from .price_metadata import finite_price, parse_price_update, price_history_metadata
from .runtime import OsservaprezziConfigEntry, take_validated_station

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.core import HomeAssistant

    from .csv_manager import CSVStationManager

_LOGGER = logging.getLogger(__name__)

RETRY_DELAYS: tuple[int, ...] = (30, 60, 120)
_UNSET = object()


class CarburantiDataUpdateCoordinator(DataUpdateCoordinator[ProcessedPayload]):
    """Coordinate API and CSV enrichment updates for a single station."""

    config_entry: OsservaprezziConfigEntry

    _fast_fail_next_refresh: bool = False
    _shutting_down: bool = False
    _refresh_finished: asyncio.Future[None] | None = None

    def __init__(
        self,
        hass: HomeAssistant,
        entry: OsservaprezziConfigEntry,
        subentry: ConfigSubentry,
        csv_manager: CSVStationManager,
    ) -> None:
        """Initialize the coordinator."""
        self.station_not_found = False
        self.last_refresh_from_cache = False
        self.last_live_refresh: datetime | None = None
        self._in_outage_fallback: bool = False
        self._fast_fail_next_refresh = False
        self._shutting_down = False
        self._manual_refresh_wakeup = asyncio.Event()
        self._cache_lock = asyncio.Lock()
        self.subentry = subentry
        self.station_id = str(subentry.data[CONF_STATION_ID])
        self._store: Store[ProcessedPayload] = Store(
            hass,
            1,
            f"{DOMAIN}.{subentry.subentry_id}.data",
            atomic_writes=True,
        )

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.station_id}",
            config_entry=entry,
            update_interval=None,
        )
        self.csv_manager = csv_manager

    async def async_restore(self) -> None:
        """Restore the last successful station payload before entity setup."""
        self.last_refresh_from_cache = False
        try:
            data = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Could not restore station %s data: %s",
                self.station_id,
                err,
            )
            return
        if self._is_valid_cached_data(data):
            self.data = cast("ProcessedPayload", data)
            self.last_refresh_from_cache = True
            _LOGGER.info(
                "Restored cached station payload for %s",
                self.station_id,
            )

    def _is_valid_cached_data(self, data: object) -> bool:
        """Return whether persisted data matches the configured station contract."""
        if not isinstance(data, dict):
            return False
        station_info = data.get("station_info")
        configured_id = self.subentry.data[CONF_STATION_ID]
        if not isinstance(station_info, dict):
            return False
        response_id = station_info.get("id")
        if (
            isinstance(response_id, bool)
            or not isinstance(response_id, (int, str))
            or isinstance(configured_id, bool)
            or not isinstance(configured_id, (int, str))
            or str(response_id) != str(configured_id)
        ):
            return False
        fuels = data.get("fuels")
        opening_hours = data.get("opening_hours")
        services = data.get("services")
        return (
            isinstance(fuels, dict)
            and all(
                isinstance(key, str) and isinstance(value, dict) for key, value in fuels.items()
            )
            and isinstance(services, list)
            and all(
                isinstance(item, (dict, int, str)) and not isinstance(item, bool)
                for item in services
            )
            and isinstance(opening_hours, list)
            and all(isinstance(item, dict) for item in opening_hours)
            and isinstance(data.get("last_update"), str)
        )

    async def async_request_manual_refresh(self) -> None:
        """Request an interactive single-attempt refresh without multi-minute retry backoff."""
        # Reuse the active update so Home Assistant does not queue another refresh.
        if (refresh_finished := self._refresh_finished) is not None:
            self._manual_refresh_wakeup.set()
            await asyncio.shield(refresh_finished)
            return

        self._fast_fail_next_refresh = True
        self._manual_refresh_wakeup.set()
        try:
            await self.async_request_refresh()
        finally:
            self._fast_fail_next_refresh = False
            self._manual_refresh_wakeup.clear()

    @staticmethod
    def _has_persisted_payload_changed(
        previous: ProcessedPayload | None,
        current: ProcessedPayload,
    ) -> bool:
        """Return True when meaningful station fields changed (ignoring volatile last_update)."""
        if previous is None:
            return True
        return any(
            previous.get(key) != current.get(key)
            for key in ("station_info", "fuels", "opening_hours", "services")
        )

    async def _async_update_data(self) -> ProcessedPayload:
        """Fetch and enrich the latest station payload."""
        refresh_finished = asyncio.get_running_loop().create_future()
        self._refresh_finished = refresh_finished
        try:
            async with self._cache_lock:
                self.station_not_found = False
                data = await self._async_fetch_station_data()
                if data is not self.data and self._has_persisted_payload_changed(self.data, data):
                    try:
                        await self._store.async_save(data)
                    except Exception as err:
                        _LOGGER.warning(
                            "Could not persist station %s data: %s",
                            self.station_id,
                            err,
                        )
                if not self.last_refresh_from_cache:
                    self.last_live_refresh = dt_util.utcnow()
                return data
        finally:
            self._manual_refresh_wakeup.clear()
            self._refresh_finished = None
            refresh_finished.set_result(None)

    async def async_clear_station_cache(self) -> None:
        """Delete this station's persisted snapshot and reset its in-memory price history."""
        async with self._cache_lock:
            await self._store.async_remove()
            if self.data is not None:
                self.data = {
                    **self.data,
                    "fuels": {
                        key: {
                            **fuel,
                            "previous_price": None,
                            "price_changed_at": None,
                            "price_history": [],
                        }
                        for key, fuel in self.data["fuels"].items()
                    },
                }
                self.async_update_listeners()

    async def _async_fetch_station_data(self) -> ProcessedPayload:
        """Fetch station data with retry handling."""
        station_id = self.station_id
        last_err: Exception | None = None
        self.station_not_found = False
        fast_fail = self._fast_fail_next_refresh
        self._manual_refresh_wakeup.clear()
        retry_delays = () if fast_fail else RETRY_DELAYS

        attempts = 0
        while True:
            attempts += 1
            try:
                data = take_validated_station(self.hass, station_id)
                if data is None:
                    if fast_fail:
                        data = await fetch_station_data(
                            self.hass, station_id, max_wait=INTERACTIVE_MAX_WAIT_SECONDS
                        )
                    else:
                        data = await fetch_station_data(self.hass, station_id)
                if not self.csv_manager.is_data_available(self.station_id):
                    _LOGGER.info("Initializing CSV station data")
                    if not await self.csv_manager.async_initialize(station_id=self.station_id):
                        _LOGGER.warning(
                            "CSV station data initialization failed; continuing without CSV enrichment"
                        )
                processed_data = self._process_station_data(data)
                if self.data:
                    prior = self.data["station_info"]
                    current = processed_data["station_info"]
                    for field in ("brand", "operator"):
                        if prior.get(field) != current.get(field):
                            _LOGGER.info(
                                "Station %s: %s changed from %s to %s",
                                station_id,
                                field,
                                prior.get(field),
                                current.get(field),
                            )
                self.last_refresh_from_cache = False
                if self._in_outage_fallback:
                    _LOGGER.info("Recovered live price updates for station %s", station_id)
                    self._in_outage_fallback = False
                return processed_data
            except aiohttp.ClientResponseError as err:
                if err.status in STATION_NOT_FOUND_STATUSES:
                    self.station_not_found = True
                    self._in_outage_fallback = False
                    raise UpdateFailed(f"Station with ID {station_id} not found") from err
                last_err = err
            except (TimeoutError, aiohttp.ClientError) as err:
                last_err = err

            if fast_fail or attempts > len(retry_delays):
                break

            delay = self._get_retry_delay(last_err, retry_delays[attempts - 1])
            _LOGGER.debug(
                "Attempt %d/%d failed for station %s, retrying in %.1fs: %s",
                attempts,
                len(retry_delays) + 1,
                station_id,
                delay,
                last_err,
            )
            fast_fail = await self._async_wait_retry_delay(delay)
            if self._shutting_down:
                break

        if self.data and self._is_transient_error(last_err):
            log_fallback = _LOGGER.debug if self._in_outage_fallback else _LOGGER.warning
            log_fallback(
                "Keeping last known data for station %s after transient update failure: %s",
                station_id,
                last_err,
            )
            self._in_outage_fallback = True
            self.last_refresh_from_cache = True
            return self.data

        raise UpdateFailed(f"Error fetching station data after {attempts} attempts: {last_err}")

    async def _async_wait_retry_delay(self, delay: float) -> bool:
        """Return whether an interactive refresh interrupted the retry delay."""
        try:
            async with asyncio.timeout(delay):
                await self._manual_refresh_wakeup.wait()
        except TimeoutError:
            pass
        woken = self._manual_refresh_wakeup.is_set()
        self._manual_refresh_wakeup.clear()
        return woken

    @staticmethod
    def _get_retry_delay(err: Exception | None, default_delay: int) -> float:
        """Return the retry delay, preferring Retry-After when available."""
        if (
            isinstance(err, aiohttp.ClientResponseError)
            and err.status == 429
            and (retry_after := parse_retry_after_seconds(err.headers)) is not None
        ):
            return retry_after
        return default_delay * uniform(0.85, 1.15)  # noqa: S311 - network retry jitter

    @staticmethod
    def _is_transient_error(err: Exception | None) -> bool:
        """Return True for recoverable request failures."""
        if isinstance(err, TimeoutError):
            return True
        if isinstance(err, aiohttp.ClientResponseError):
            return err.status not in STATION_NOT_FOUND_STATUSES
        return isinstance(err, aiohttp.ClientError)

    def _get_station_coordinates(
        self,
        station_id: str | None,
        *,
        csv_station: Mapping[str, Any] | object | None = _UNSET,
    ) -> dict[str, float | str] | None:
        """Get station coordinates using CSV data only."""
        if not station_id:
            _LOGGER.warning("No station ID provided for coordinate lookup")
            return None

        resolved_station = (
            self.csv_manager.get_station_by_id(str(station_id))
            if csv_station is _UNSET
            else cast("Mapping[str, Any] | None", csv_station)
        )
        if not resolved_station:
            _LOGGER.warning("Station %s not found in CSV data", station_id)
            return None

        latitude = resolved_station.get("latitude")
        longitude = resolved_station.get("longitude")
        if latitude is None or longitude is None:
            _LOGGER.warning("Station %s found in CSV but missing coordinates", station_id)
            return None

        parsed_latitude = parse_coordinate(latitude, -90, 90)
        parsed_longitude = parse_coordinate(longitude, -180, 180)
        if (
            parsed_latitude is None
            or parsed_longitude is None
            or (parsed_latitude == 0.0 and parsed_longitude == 0.0)
        ):
            _LOGGER.warning("Station %s has invalid CSV coordinates", station_id)
            return None

        _LOGGER.debug(
            "Found coordinates for station %s: %s, %s",
            station_id,
            parsed_latitude,
            parsed_longitude,
        )
        return {
            "latitude": parsed_latitude,
            "longitude": parsed_longitude,
            "source": "csv",
        }

    def _parse_iso_datetime(self, datetime_str: str | None) -> str | None:
        """Normalize an ISO datetime string for entity attributes."""
        if not isinstance(datetime_str, str) or not datetime_str:
            return None

        parsed_dt = dt_util.parse_datetime(datetime_str)
        if parsed_dt is None:
            try:
                parsed_dt = datetime.fromisoformat(datetime_str.replace("Z", "+00:00"))
            except TypeError, ValueError:
                _LOGGER.warning("Failed to parse datetime: %s", datetime_str)
                return None

        if parsed_dt.tzinfo is None:
            local_timezone = dt_util.get_default_time_zone()
            if not isinstance(local_timezone, tzinfo):
                local_timezone = UTC
            parsed_dt = parsed_dt.replace(tzinfo=local_timezone)
        return parsed_dt.replace(microsecond=0).isoformat()

    def _deduplicate_fuels(
        self, fuels: list[FuelPayload]
    ) -> list[tuple[str, str, str, FuelPayload]]:
        """Deduplicate fuel rows per key, preferring positive prices and newest insertDate."""
        selected: dict[str, tuple[tuple[int, float, int], str, str, FuelPayload]] = {}
        for index, fuel in enumerate(fuels):
            fuel_name = clean_text(fuel.get("name")) or "Unknown"
            # Preserve the "servito" suffix in stored fuel keys and entity IDs.
            service_type = ServiceMode.SELF if fuel.get("isSelf") else "servito"
            fuel_key = f"{fuel_name}_{service_type}"
            price = finite_price(fuel.get("price"))
            has_positive_price = 1 if price is not None and price > 0 else 0
            insert_iso = self._parse_iso_datetime(fuel.get("insertDate"))
            insert_dt = parse_price_update(insert_iso) if insert_iso is not None else None
            insert_ts = insert_dt.timestamp() if insert_dt is not None else float("-inf")
            rank = (has_positive_price, insert_ts, index)
            existing = selected.get(fuel_key)
            if existing is None or rank >= existing[0]:
                selected[fuel_key] = (rank, fuel_name, service_type, fuel)
        return [
            (fuel_key, fuel_name, service_type, fuel)
            for fuel_key, (_, fuel_name, service_type, fuel) in selected.items()
        ]

    @staticmethod
    def _update_fuel_history(
        old_history: object,
        *,
        history_cutoff: str,
        today: str,
        fuel_name: str,
        finite_new_price: float | None,
    ) -> list[dict[str, Any]]:
        """Prune old observations and append today's plausible price."""
        history_by_date: dict[str, dict[str, Any]] = {}
        for item in old_history if isinstance(old_history, list) else []:
            if isinstance(item, dict) and isinstance(item.get("date"), str):
                try:
                    recorded_date = date.fromisoformat(item["date"])
                except ValueError:
                    continue
                if recorded_date.isoformat() != item["date"] or item["date"] < history_cutoff:
                    continue
                recorded_price = finite_price(item.get("price"))
                if recorded_price is not None and recorded_price > 0:
                    entry: dict[str, Any] = {
                        "date": item["date"],
                        "price": recorded_price,
                    }
                    recorded_minimum = finite_price(item.get("min_price"))
                    if recorded_minimum is not None and 0 < recorded_minimum < recorded_price:
                        entry["min_price"] = recorded_minimum
                    recorded_maximum = finite_price(item.get("max_price"))
                    if recorded_maximum is not None and recorded_maximum > recorded_price:
                        entry["max_price"] = recorded_maximum
                    history_by_date[item["date"]] = entry
        if (
            finite_new_price is not None
            and finite_new_price > 0
            and not is_suspect_price(finite_new_price, fuel_name)
        ):
            old_sample = history_by_date.get(today, {})
            sample: dict[str, Any] = {"date": today, "price": finite_new_price}
            if (
                old_minimum := old_sample.get("min_price", old_sample.get("price"))
            ) is not None and old_minimum < finite_new_price:
                sample["min_price"] = old_minimum
            if (
                old_maximum := old_sample.get("max_price", old_sample.get("price"))
            ) is not None and old_maximum > finite_new_price:
                sample["max_price"] = old_maximum
            history_by_date[today] = sample
        return [history_by_date[day] for day in sorted(history_by_date)]

    def _process_station_data(self, data: StationPayload) -> ProcessedPayload:
        """Process the raw data from a single station API call."""
        station_id = data.get("id")
        station_id_str = str(station_id) if station_id is not None else None
        csv_station = (
            self.csv_manager.get_station_by_id(station_id_str)
            if station_id_str is not None
            else None
        )
        coordinates = self._get_station_coordinates(station_id_str, csv_station=csv_station)
        now = dt_util.now().replace(microsecond=0)
        now_iso = now.isoformat()
        history_days = int(
            self.config_entry.options.get(CONF_PRICE_HISTORY_DAYS, DEFAULT_PRICE_HISTORY_DAYS)
        )
        history_cutoff = (now.date() - timedelta(days=history_days - 1)).isoformat()

        station_info: ProcessedStationInfo = {
            "id": station_id_str,
            "name": clean_text(data.get("name")),
            "nomeImpianto": clean_text(data.get("nomeImpianto")),
            "address": clean_text(data.get("address"))
            or (clean_text(csv_station.get("address")) if csv_station else None),
            "brand": normalize_brand(data.get("brand"))
            or (normalize_brand(csv_station.get("brand")) if csv_station else None),
            "company": clean_text(data.get("company")),
            "phoneNumber": clean_text(data.get("phoneNumber")),
            "email": clean_text(data.get("email")),
            "website": clean_text(data.get("website")),
            "latitude": cast("float", coordinates["latitude"]) if coordinates else None,
            "longitude": cast("float", coordinates["longitude"]) if coordinates else None,
            "operator": clean_text(csv_station.get("operator")) if csv_station else None,
            "station_type": clean_text(csv_station.get("station_type")) if csv_station else None,
            "municipality": clean_text(csv_station.get("municipality")) if csv_station else None,
            "province": clean_text(csv_station.get("province")) if csv_station else None,
            "coordinate_source": cast("str", coordinates.get("source")) if coordinates else None,
        }
        opening_hours = data.get("orariapertura", [])
        existing_opening_hours = (self.data or {}).get("opening_hours")
        if existing_opening_hours is not None and opening_hours == existing_opening_hours:
            opening_hours = existing_opening_hours
        processed_data = cast(
            "ProcessedPayload",
            {
                "station_info": station_info,
                "fuels": {},
                "services": data.get("services", []),
                "opening_hours": opening_hours,
                "last_update": now_iso,
            },
        )

        station_options = {**self.config_entry.options, **self.subentry.data}
        tracked_fuels = {
            cleaned.lower()
            for fuel in station_options.get(CONF_TRACKED_FUELS, [])
            if (cleaned := str(fuel).strip())
        }
        tracked_service_modes = {
            normalize_service_mode(mode)
            for mode in station_options.get(CONF_TRACKED_SERVICE_MODES, [])
        }
        today_iso = now.date().isoformat()
        existing_fuels = (self.data or {}).get("fuels", {})

        for fuel_key, fuel_name, service_type, fuel in self._deduplicate_fuels(
            data.get("fuels", [])
        ):
            service_mode = normalize_service_mode(service_type)
            new_price = fuel.get("price")
            finite_new_price = finite_price(new_price)
            existing_fuel = existing_fuels.get(fuel_key)
            if existing_fuel and (
                new_price == existing_fuel.get("price")
                or finite_new_price is None
                or finite_new_price <= 0
            ):
                previous_price = existing_fuel.get("previous_price")
                price_changed_at = existing_fuel.get("price_changed_at")
            else:
                existing_price = existing_fuel.get("price") if existing_fuel else None
                finite_existing = finite_price(existing_price)
                if finite_existing is not None and finite_existing > 0:
                    previous_price = existing_price
                    price_changed_at = now_iso
                else:
                    previous_price = existing_fuel.get("previous_price") if existing_fuel else None
                    price_changed_at = (
                        existing_fuel.get("price_changed_at") if existing_fuel else None
                    )

            history = self._update_fuel_history(
                existing_fuel.get("price_history") if existing_fuel else None,
                history_cutoff=history_cutoff,
                today=today_iso,
                fuel_name=fuel_name,
                finite_new_price=finite_new_price,
            )

            finite_previous_price = (
                finite_price(existing_fuel.get("price")) if existing_fuel else None
            )
            bus = getattr(self.hass, "bus", None)
            if (
                finite_previous_price is not None
                and finite_previous_price > 0
                and finite_new_price is not None
                and finite_new_price > 0
                and finite_previous_price != finite_new_price
                and bus is not None
                and (not tracked_service_modes or service_mode in tracked_service_modes)
                and (
                    not tracked_fuels
                    or fuel_name.lower() in tracked_fuels
                    or fuel_display_name(fuel_name).lower() in tracked_fuels
                )
            ):
                metadata = price_history_metadata(finite_new_price, history, today=now.date())
                bus.async_fire(
                    EVENT_PRICE_CHANGED,
                    {
                        "station_id": str(station_id),
                        "subentry_id": self.subentry.subentry_id,
                        "station_name": station_info.get("name")
                        or station_info.get("nomeImpianto"),
                        "fuel": fuel_name,
                        "fuel_name": fuel_display_name(fuel_name),
                        "unit": fuel_unit(fuel_name),
                        "fuel_key": fuel_key,
                        "service_mode": service_mode,
                        "old_price": finite_previous_price,
                        "new_price": finite_new_price,
                        "delta": round(finite_new_price - finite_previous_price, 3),
                        "is_30d_low": metadata["is_30d_low"],
                        "vs_avg_30d_pct": metadata["vs_avg_30d_pct"],
                        "direction": PriceDirection.UP
                        if finite_new_price > finite_previous_price
                        else PriceDirection.DOWN,
                    },
                )

            processed_fuel: ProcessedFuel = {
                "price": new_price,
                "last_update": self._parse_iso_datetime(fuel.get("insertDate")),
                "validity_date": self._parse_iso_datetime(fuel.get("validityDate")),
                "fuel_id": fuel.get("fuelId"),
                "is_self": fuel.get("isSelf"),
                "service_area_id": fuel.get("serviceAreaId"),
                "previous_price": previous_price,
                "price_changed_at": price_changed_at,
                "price_history": history,
            }
            if existing_fuel is not None and processed_fuel == existing_fuel:
                processed_fuel = existing_fuel
            processed_data["fuels"][fuel_key] = processed_fuel

        return processed_data

    async def async_shutdown(self) -> None:
        """Wake any pending retry backoff and shut down the coordinator."""
        self._shutting_down = True
        self._manual_refresh_wakeup.set()
        await super().async_shutdown()

    async def async_force_csv_update(self) -> bool:
        """Force an immediate CSV update."""
        _LOGGER.info("Forcing immediate CSV data update")
        return await self.csv_manager.async_update_csv_data(force_update=True)
