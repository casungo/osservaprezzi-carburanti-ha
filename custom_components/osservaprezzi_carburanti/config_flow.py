from __future__ import annotations

import logging
import re
from abc import abstractmethod
from datetime import datetime, timedelta
from functools import partial
from math import isfinite
from time import monotonic
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

import aiohttp

from homeassistant import config_entries, data_entry_flow
from homeassistant.config_entries import (
    ConfigFlowContext,
    ConfigFlowResult,
    SubentryFlowContext,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowContext, FlowHandler, FlowResult
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry
from homeassistant.helpers.selector import (
    AreaSelector,
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    LabelSelector,
    LocationSelector,
    LocationSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)
from homeassistant.util import dt as dt_util

from .api import (
    INTERACTIVE_MAX_WAIT_SECONDS,
    STATION_NOT_FOUND_STATUSES,
    fetch_station_data,
)
from .const import (
    CONF_CRON_EXPRESSION,
    CONF_CUSTOM_HOLIDAYS,
    CONF_CUSTOM_NAME,
    CONF_DEFAULT_CONSUMPTION,
    CONF_DEFAULT_REFUEL_QUANTITY,
    CONF_MARKET_SUMMARY_AREAS,
    CONF_MARKET_SUMMARY_ENABLED,
    CONF_MARKET_SUMMARY_EXCLUDE_STALE,
    CONF_MARKET_SUMMARY_EXCLUDE_SUSPECT,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MARKET_SUMMARY_LABELS,
    CONF_MARKET_SUMMARY_ONLY_OPEN,
    CONF_MARKET_SUMMARY_SERVICE_MODE,
    CONF_MARKET_SUMMARY_STATION_TYPE,
    CONF_PRICE_HISTORY_DAYS,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_CRON_EXPRESSION,
    DEFAULT_MARKET_SUMMARY_ENABLED,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_SUSPECT,
    DEFAULT_MARKET_SUMMARY_ONLY_OPEN,
    DEFAULT_MARKET_SUMMARY_SERVICE_MODE,
    DEFAULT_PRICE_HISTORY_DAYS,
    DEFAULT_PRICE_STALE_HOURS,
    DOMAIN,
    HUB_UNIQUE_ID,
    MARKET_SUMMARY_FUELS,
    PRICE_HISTORY_DAY_OPTIONS,
    PRICE_STALE_HOUR_OPTIONS,
    SUBENTRY_TYPE_STATION,
    ServiceMode,
)
from .cron_helper import CronSimError, cron_has_short_interval, get_next_run_time
from .csv_manager import RegistrySnapshot, RegistryUnavailableError, get_shared_csv_manager
from .data_helpers import (
    as_coordinate,
    fuel_display_name,
    market_fuel_slug,
    normalize_service_mode,
    parse_coordinate,
)
from .discovery import (
    StationCandidate,
    find_nearby_stations,
    find_nearby_stations_with_count,
    find_stations_by_area,
    find_stations_by_area_with_count,
)
from .runtime import (
    OsservaprezziConfigEntry,
    StationRuntimeData,
    cache_validated_station,
)
from .schedule import valid_custom_holidays

if TYPE_CHECKING:
    from collections.abc import Iterable

from .schema import flow_schema as vol

_DEFAULT_FIND_NEARBY_STATIONS = find_nearby_stations
_DEFAULT_FIND_STATIONS_BY_AREA = find_stations_by_area
_LOGGER = logging.getLogger(__name__)

CONF_RADIUS_KM = "radius_km"
CONF_LATITUDE = "latitude"
CONF_LONGITUDE = "longitude"
CONF_MUNICIPALITY = "municipality"
CONF_PROVINCE = "province"
CONF_TEXT_FILTER = "text_filter"
CONF_STATION_TYPE = "station_type"
CONF_ADVANCED_FILTERS = "advanced_filters"
CONF_REFRESH_REGISTRY = "refresh_registry"
CONF_REFINE_SEARCH = "refine_search"
CONF_MARKET_SUMMARY = "market_summary"
CONF_PREVIEW_CRON = "preview_cron"
CONF_RESET_TO_HUB_DEFAULTS = "reset_to_hub_defaults"
CONF_REGISTRY_NAME = "registry_name"
CONF_RESULT_LIMIT = "result_limit"
DEFAULT_RADIUS_KM = 5
DEFAULT_RESULT_LIMIT = 20
MAX_RADIUS_KM = 200
MAX_RESULT_LIMIT = 100
CONF_REFRESH_SCHEDULE = "refresh_schedule"
REFRESH_SCHEDULES = {
    "daily": DEFAULT_CRON_EXPRESSION,
    "twice_daily": "30 7,19 * * *",
    "every_six_hours": "0 */6 * * *",
    "weekdays": "0 8 * * 1-5",
    "mimit_smart": "45 8,13,19 * * *",
}
DISCOVERY_STEPS = ["home", "coordinates", "zone", "area", "station_id"]
STATION_DEFAULTS = {
    CONF_CRON_EXPRESSION: DEFAULT_CRON_EXPRESSION,
    CONF_PRICE_STALE_HOURS: DEFAULT_PRICE_STALE_HOURS,
    CONF_TRACKED_FUELS: [],
    CONF_TRACKED_SERVICE_MODES: [],
}


def _section_fields(key: str, fields: dict[Any, Any]) -> dict[Any, Any]:
    """Group fields where Home Assistant supplies the section serializer."""
    section = getattr(data_entry_flow, "section", None)
    if section is None:
        return fields
    return {vol.Optional(key): section(vol.Schema(fields), {"collapsed": True})}


def _flatten_section(user_input: dict[str, Any], key: str) -> dict[str, Any]:
    """Flatten form sections while accepting direct field submissions."""
    return {
        **{field: value for field, value in user_input.items() if field != key},
        **user_input.get(key, {}),
    }


def _normalize_station_id(value: str) -> str:
    """Accept an ID or a link to the public station details page."""
    value = value.strip()
    if "://" not in value:
        return value
    try:
        url = urlsplit(value)
    except ValueError as err:
        raise InvalidStation("Invalid station URL") from err
    match = re.fullmatch(r"/ospzSearch/dettaglio/([0-9]+)/?", url.path)
    if (
        url.scheme not in {"https", "http"}
        or url.hostname not in {"carburanti.mise.gov.it", "carburanti.mimit.gov.it"}
        or match is None
    ):
        raise InvalidStation("Invalid station URL")
    return match[1]


def _custom_cron_form(
    current_cron: str, user_input: dict[str, Any] | None
) -> tuple[str | None, dict[str, str], dict[str, str]]:
    """Validate the submitted cron expression and prepare the local-time preview."""
    cron = current_cron if user_input is None else user_input[CONF_CRON_EXPRESSION].strip()
    errors: dict[str, str] = {}
    runs: list[datetime] = []
    try:
        run = dt_util.now()
        for _ in range(3):
            run = get_next_run_time(cron, run)
            runs.append(run)
        if user_input is not None and cron_has_short_interval(cron, timedelta(minutes=15)):
            errors[CONF_CRON_EXPRESSION] = "cron_too_frequent"
    except CronSimError, StopIteration, TypeError, ValueError:
        if user_input is not None:
            errors[CONF_CRON_EXPRESSION] = "invalid_cron_expression"
    save = user_input is not None and not errors and not user_input.get(CONF_PREVIEW_CRON)
    return (
        (cron if save else None),
        errors,
        {"next_runs": " · ".join(map(_format_datetime, runs)) or "—"},
    )


def _custom_cron_schema(current_cron: str) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_CRON_EXPRESSION, default=current_cron): str,
            vol.Optional(CONF_PREVIEW_CRON, default=False): BooleanSelector(),
        }
    )


def _format_datetime(value: datetime | None) -> str:
    """Format a timestamp in the Home Assistant local timezone."""
    return dt_util.as_local(value).strftime("%Y-%m-%d %H:%M %Z") if value else "—"


def _next_run(cron: str) -> str:
    """Format the active schedule's next refresh in Home Assistant's timezone."""
    try:
        return _format_datetime(get_next_run_time(cron))
    except CronSimError, StopIteration:
        return "—"


def _normalize_fuel_list(values: Iterable[str], *, require_slug: bool = False) -> list[str]:
    """Trim fuel labels and keep the first label for each valid fuel."""
    fuels: dict[str, str] = {}
    for value in values:
        fuel = value.strip()
        key = market_fuel_slug(fuel) if require_slug else fuel.casefold()
        if key:
            fuels.setdefault(key, fuel)
    return list(fuels.values())


def _fuel_options(tracked_fuels: list[str], stations: Iterable[StationRuntimeData]) -> list[str]:
    """Combine saved fuels, common fuels and fuels reported by the stations."""
    reported_fuels = (
        fuel_display_name(key.rsplit("_", 1)[0])
        for station in stations
        for key in (station.coordinator.data or {}).get("fuels", {})
    )
    options: dict[str, str] = {}
    for fuel in (*tracked_fuels, *MARKET_SUMMARY_FUELS.values(), *reported_fuels):
        options.setdefault(fuel.casefold(), fuel)
    return list(options.values())


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class RateLimited(CannotConnect):
    """Error to indicate that the upstream service rate-limited the request."""


class InvalidStation(HomeAssistantError):
    """Error to indicate there is an invalid station."""


async def _validate_station(hass: HomeAssistant, station_id: str) -> dict[str, Any]:
    """Validate the station_id by making an API call."""
    normalized_station_id = _normalize_station_id(station_id)
    if not normalized_station_id:
        raise InvalidStation("Station ID is empty")

    try:
        data = await fetch_station_data(
            hass, normalized_station_id, max_wait=INTERACTIVE_MAX_WAIT_SECONDS
        )
        if not data.get("id") or not data.get("name"):
            raise InvalidStation("Invalid station data received")
        return {"name": data["name"], "payload": data, "validated_at": monotonic()}
    except aiohttp.ClientResponseError as err:
        if err.status in STATION_NOT_FOUND_STATUSES:
            raise InvalidStation("Station not found") from err
        if err.status == 429:
            raise RateLimited("Service rate limit exceeded") from err
        raise CannotConnect(f"Service error: {err.status}") from err
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect(f"Connection error: {err}") from err


class _StationDiscoveryMixin[ContextT: FlowContext, ResultT: FlowResult[Any, Any], HandlerT](
    FlowHandler[ContextT, ResultT, HandlerT]
):
    """Share station discovery between hub setup and station subentries."""

    _multiple_selection = False

    def _is_multiple_selection(self) -> bool:
        """Whether this flow accepts several stations in one submission."""
        return self._multiple_selection

    def __init__(self) -> None:
        """Keep search suggestions only for the lifetime of this flow."""
        super().__init__()
        self._search_inputs: dict[str, dict[str, Any]] = {}
        self._nearby_candidates: tuple[StationCandidate, ...] = ()
        self._registry_updated = "—"
        self._search_step_id = "home"
        self._result_limit = DEFAULT_RESULT_LIMIT
        self._total_matches: int | None = None
        self._pending_stations: dict[str, dict[str, Any]] = {}
        self._confirm_return_step = "station_id"
        self._failed_station = ""
        self._failed_station_id = ""

    @abstractmethod
    def _configured_station_ids(self) -> set[str]:
        """Return station IDs already configured on the hub."""

    @abstractmethod
    async def _async_create_selected_stations(
        self, station_ids: list[str], station_info: dict[str, dict[str, Any]]
    ) -> ResultT:
        """Save the selected stations in the current flow."""

    async def _async_create_station_entry(
        self,
        station_id: str,
        station_info: dict[str, Any] | None = None,
    ) -> ResultT:
        normalized = _normalize_station_id(station_id)
        if normalized in self._configured_station_ids():
            return self.async_abort(reason="already_configured")
        station_info = station_info or await _validate_station(self.hass, normalized)
        return await self._async_confirm_selection({normalized: station_info}, "station_id")

    async def _async_confirm_selection(
        self, stations: dict[str, dict[str, Any]], return_step: str
    ) -> ResultT:
        """Show reported fuels before saving validated stations."""
        self._pending_stations = stations
        self._confirm_return_step = return_step
        return await self.async_step_confirm_stations()

    async def async_step_confirm_stations(
        self, user_input: dict[str, Any] | None = None
    ) -> ResultT:
        """Save the validated selection or go back to revise it."""
        if user_input is not None and user_input.get(CONF_REFINE_SEARCH):
            if self._confirm_return_step == "select_station":
                return await self._async_step_select_station()
            return await self.async_step_station_id()
        stations = self._pending_stations
        if user_input is not None or not any("payload" in info for info in stations.values()):
            return await self._async_create_selected_stations(list(stations), stations)

        reported = []
        for station_id, info in stations.items():
            fuels = dict.fromkeys(
                fuel_display_name(fuel["name"]) for fuel in info["payload"]["fuels"]
            )
            reported.append(f"- {info['name']} (ID {station_id}) — {', '.join(fuels) or '—'}")
        return self.async_show_form(
            step_id="confirm_stations",
            data_schema=vol.Schema(
                {vol.Optional(CONF_REFINE_SEARCH, default=False): BooleanSelector()}
            ),
            description_placeholders={"station_fuels": "\n".join(reported)},
        )

    async def _handle_station_input(
        self, user_input: dict[str, Any] | None, step_id: str
    ) -> ResultT:
        """Handle station ID input for any config flow step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                station_id = str(user_input.get(CONF_STATION_ID) or "")
                if self._is_multiple_selection() and step_id == "station_id":
                    raw_tokens = station_id.replace(",", " ").split()
                    station_ids = list(
                        dict.fromkeys(_normalize_station_id(token) or token for token in raw_tokens)
                    )
                    if len(station_ids) > 1:
                        if self._configured_station_ids().intersection(station_ids):
                            return self.async_abort(reason="already_configured")
                        stations = {
                            value: await _validate_station(self.hass, value)
                            for value in station_ids
                        }
                        return await self._async_create_selected_stations(station_ids, stations)
                    if station_ids:
                        station_id = station_ids[0]
                return await self._async_create_station_entry(station_id)
            except InvalidStation:
                errors[CONF_STATION_ID] = "invalid_station"
            except RateLimited:
                errors[CONF_STATION_ID] = "rate_limited"
            except CannotConnect:
                errors[CONF_STATION_ID] = "cannot_connect"
            except (TypeError, ValueError) as err:
                _LOGGER.exception("Unexpected station validation error: %s", err)
                errors[CONF_STATION_ID] = "unknown"

        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_STATION_ID): str}), user_input
            ),
            errors=errors,
        )

    async def async_step_station_id(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Set up a station from its Osservaprezzi ID."""
        return await self._handle_station_input(user_input, "station_id")

    async def async_step_home(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Find stations near Home Assistant's configured home."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._search_inputs["home"] = dict(user_input)
            latitude = as_coordinate(self.hass.config.latitude, -90, 90)
            longitude = as_coordinate(self.hass.config.longitude, -180, 180)
            if latitude is None or longitude is None:
                errors["base"] = "home_location_unavailable"
            else:
                result, error = await self._async_search_nearby(
                    latitude=latitude,
                    longitude=longitude,
                    user_input=user_input,
                    source_step="home",
                )
                if result is not None:
                    return result
                errors["base"] = cast("str", error)

        return self.async_show_form(
            step_id="home",
            data_schema=self.add_suggested_values_to_schema(
                self._nearby_search_schema(),
                self._search_inputs.get("home"),
            ),
            errors=errors,
        )

    async def async_step_coordinates(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Find stations near manually supplied coordinates."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._search_inputs["coordinates"] = dict(user_input)
            try:
                location = user_input.get("location", user_input)
                latitude = parse_coordinate(location[CONF_LATITUDE], -90, 90)
                longitude = parse_coordinate(location[CONF_LONGITUDE], -180, 180)
                if latitude is None or longitude is None:
                    raise ValueError("Coordinates are out of range")
            except KeyError, OverflowError, TypeError, ValueError:
                errors["base"] = "invalid_location"
            else:
                radius = location.get("radius")
                if radius is None:
                    radius = user_input.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)
                    units_per_km = 1
                else:
                    units_per_km = 1000
                try:
                    if isinstance(radius, bool):
                        raise ValueError("Search radius must be numeric")
                    radius_km = float(radius) / units_per_km
                    if not isfinite(radius_km) or not 0 < radius_km <= MAX_RADIUS_KM:
                        raise ValueError("Search radius is out of range")
                except OverflowError, TypeError, ValueError:
                    errors["base"] = "invalid_radius"
                else:
                    result, error = await self._async_search_nearby(
                        latitude=latitude,
                        longitude=longitude,
                        user_input={**user_input, CONF_RADIUS_KM: radius_km},
                        source_step="coordinates",
                    )
                    if result is not None:
                        return result
                    errors["base"] = cast("str", error)

        suggested = dict(self._search_inputs.get("coordinates", {}))
        if "location" not in suggested:
            home_latitude = as_coordinate(self.hass.config.latitude, -90, 90)
            home_longitude = as_coordinate(self.hass.config.longitude, -180, 180)
            if home_latitude is not None and home_longitude is not None:
                suggested["location"] = {
                    CONF_LATITUDE: home_latitude,
                    CONF_LONGITUDE: home_longitude,
                    "radius": DEFAULT_RADIUS_KM * 1000,
                }

        fields = {
            vol.Required("location"): LocationSelector(LocationSelectorConfig(radius=True)),
            **_section_fields(CONF_ADVANCED_FILTERS, self._common_search_fields()),
        }
        return self.async_show_form(
            step_id="coordinates",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), suggested),
            errors=errors,
        )

    async def async_step_zone(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Find stations using coordinates from a Home Assistant entity."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._search_inputs["zone"] = dict(user_input)
            state = self.hass.states.get(user_input.get("zone", ""))
            attributes = state.attributes if state is not None else {}
            latitude = as_coordinate(attributes.get(CONF_LATITUDE), -90, 90)
            longitude = as_coordinate(attributes.get(CONF_LONGITUDE), -180, 180)
            if latitude is None or longitude is None:
                errors["base"] = "invalid_location"
            else:
                result, error = await self._async_search_nearby(
                    latitude=latitude,
                    longitude=longitude,
                    user_input=user_input,
                    source_step="zone",
                )
                if result is not None:
                    return result
                errors["base"] = cast("str", error)
        return self.async_show_form(
            step_id="zone",
            data_schema=self.add_suggested_values_to_schema(
                self._nearby_search_schema(
                    {
                        vol.Required("zone"): EntitySelector(
                            EntitySelectorConfig(domain=["zone", "person", "device_tracker"])
                        ),
                    }
                ),
                self._search_inputs.get("zone"),
            ),
            errors=errors,
        )

    async def async_step_area(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Find stations by municipality and optional province."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._search_inputs["area"] = dict(user_input)
            filters = _flatten_section(user_input, CONF_ADVANCED_FILTERS)
            municipality = str(filters.get(CONF_MUNICIPALITY) or "").strip()
            province = str(filters.get(CONF_PROVINCE) or "").strip()
            try:
                limit, text_filter, station_type = self._search_filters(filters)
                if not any((municipality, province, text_filter, station_type)):
                    errors["base"] = "at_least_one_filter"
                else:
                    manager = get_shared_csv_manager(self.hass)
                    snapshot = await self._async_search_registry(filters)
                    stations = (
                        await manager.async_stations_for_province(snapshot, province)
                        if province
                        else snapshot.stations
                    )
                    if find_stations_by_area is _DEFAULT_FIND_STATIONS_BY_AREA:
                        candidates, total_matches = await self.hass.async_add_executor_job(
                            partial(
                                find_stations_by_area_with_count,
                                stations,
                                municipality=municipality,
                                province=province,
                                text_filter=text_filter,
                                station_type=station_type,
                                limit=limit,
                            )
                        )
                    else:
                        candidates = await self.hass.async_add_executor_job(
                            partial(
                                find_stations_by_area,
                                stations,
                                municipality=municipality,
                                province=province,
                                text_filter=text_filter,
                                station_type=station_type,
                                limit=None,
                            )
                        )
                        total_matches = len(candidates)
                    if candidates:
                        self._store_search_results(
                            candidates, snapshot, "area", limit, total_matches=total_matches
                        )
                        return await self._async_step_select_station()
                    errors["base"] = "no_stations_found"
            except RegistryUnavailableError:
                errors["base"] = "registry_unavailable"
            except (TypeError, ValueError) as err:
                _LOGGER.exception("Unexpected area station search error: %s", err)
                errors["base"] = "unknown"
        else:
            manager = get_shared_csv_manager(self.hass)
            if not manager.registry_provinces():
                await manager.async_load_cached_data()

        return self.async_show_form(
            step_id="area",
            data_schema=self.add_suggested_values_to_schema(
                self._area_search_schema(),
                self._search_inputs.get("area"),
            ),
            errors=errors,
        )

    async def _async_search_registry(self, filters: dict[str, Any]) -> RegistrySnapshot:
        """Read the local registry, refreshing it first when requested."""
        manager = get_shared_csv_manager(self.hass)
        if filters.get(CONF_REFRESH_REGISTRY) and not await manager.async_update_csv_data(
            force_update=True
        ):
            raise RegistryUnavailableError("The station registry could not be refreshed")
        return await manager.async_ensure_registry(allow_stale=True)

    async def _async_search_nearby(
        self,
        *,
        latitude: float,
        longitude: float,
        user_input: dict[str, Any],
        source_step: str,
    ) -> tuple[ResultT | None, str | None]:
        """Run a local coordinate search and return a flow result or error key."""
        try:
            user_input = _flatten_section(user_input, CONF_ADVANCED_FILTERS)
            radius_km = float(user_input[CONF_RADIUS_KM])
            if not 0 < radius_km <= MAX_RADIUS_KM:
                raise ValueError("Nearby search radius is out of range")
            limit, text_filter, station_type = self._search_filters(user_input)
            snapshot = await self._async_search_registry(user_input)
            if find_nearby_stations is _DEFAULT_FIND_NEARBY_STATIONS:
                candidates, total_matches = await self.hass.async_add_executor_job(
                    partial(
                        find_nearby_stations_with_count,
                        snapshot.stations,
                        latitude=latitude,
                        longitude=longitude,
                        radius_km=radius_km,
                        limit=limit,
                        text_filter=text_filter,
                        station_type=station_type,
                    )
                )
            else:
                candidates = await self.hass.async_add_executor_job(
                    partial(
                        find_nearby_stations,
                        snapshot.stations,
                        latitude=latitude,
                        longitude=longitude,
                        radius_km=radius_km,
                        limit=None,
                        text_filter=text_filter,
                        station_type=station_type,
                    )
                )
                total_matches = len(candidates)
            if not candidates:
                return None, "no_stations_found"
            self._store_search_results(
                candidates, snapshot, source_step, limit, total_matches=total_matches
            )
            return await self._async_step_select_station(), None
        except RegistryUnavailableError:
            return None, "registry_unavailable"
        except (KeyError, TypeError, ValueError) as err:
            _LOGGER.exception("Unexpected nearby station search error: %s", err)
            return None, "unknown"

    @staticmethod
    def _search_filters(user_input: dict[str, Any]) -> tuple[int, str | None, str | None]:
        """Validate and normalize common local-search fields."""
        limit = int(user_input.get(CONF_RESULT_LIMIT, DEFAULT_RESULT_LIMIT))
        if not 0 < limit <= MAX_RESULT_LIMIT:
            raise ValueError("Result limit is out of range")
        text_filter = str(user_input.get(CONF_TEXT_FILTER) or "").strip() or None
        station_type = str(user_input.get(CONF_STATION_TYPE) or "").strip() or None
        return limit, text_filter, station_type

    def _common_search_fields(self) -> dict[Any, Any]:
        """Return common optional registry search fields."""
        station_types = self._registry_station_types()
        station_type_selector: Any = (
            SelectSelector(SelectSelectorConfig(options=list(station_types), custom_value=True))
            if station_types
            else str
        )
        return {
            vol.Optional(CONF_TEXT_FILTER, default=""): str,
            vol.Optional(CONF_REFRESH_REGISTRY, default=False): BooleanSelector(),
            vol.Optional(CONF_STATION_TYPE, default=""): station_type_selector,
            vol.Required(
                CONF_RESULT_LIMIT,
                default=DEFAULT_RESULT_LIMIT,
            ): NumberSelector(
                NumberSelectorConfig(
                    min=1,
                    max=MAX_RESULT_LIMIT,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
        }

    def _nearby_search_schema(
        self,
        extra_fields: dict[Any, Any] | None = None,
    ) -> vol.Schema:
        """Build a coordinate-based search schema."""
        fields = dict(extra_fields or {})
        fields[vol.Required(CONF_RADIUS_KM, default=DEFAULT_RADIUS_KM)] = NumberSelector(
            NumberSelectorConfig(
                min=0.1,
                max=MAX_RADIUS_KM,
                step=0.1,
                unit_of_measurement="km",
                mode=NumberSelectorMode.BOX,
            )
        )
        fields.update(_section_fields(CONF_ADVANCED_FILTERS, self._common_search_fields()))
        return vol.Schema(fields)

    def _area_search_schema(self) -> vol.Schema:
        """Build a municipality-based search schema."""
        provinces = get_shared_csv_manager(self.hass).registry_provinces()
        fields: dict[Any, Any] = {
            vol.Optional(CONF_MUNICIPALITY): str,
            vol.Optional(CONF_PROVINCE): SelectSelector(
                SelectSelectorConfig(options=list(provinces), custom_value=True)
            ),
        }
        fields.update(_section_fields(CONF_ADVANCED_FILTERS, self._common_search_fields()))
        return vol.Schema(fields)

    def _registry_station_types(self) -> tuple[str, ...]:
        """Read station-type suggestions from the in-memory registry cache."""
        return get_shared_csv_manager(self.hass).registry_station_types()

    def _store_search_results(
        self,
        candidates: tuple[StationCandidate, ...],
        snapshot: RegistrySnapshot,
        source_step: str,
        result_limit: int = DEFAULT_RESULT_LIMIT,
        *,
        total_matches: int | None = None,
    ) -> None:
        """Keep public station candidates and registry status for selection."""
        self._total_matches = len(candidates) if total_matches is None else total_matches
        self._nearby_candidates = candidates[:result_limit]
        self._registry_updated = _format_datetime(snapshot.updated_at)
        self._search_step_id = source_step
        self._result_limit = result_limit

    async def async_step_select_station(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Select a station from fresh nearby results."""
        return await self._async_step_select_station(user_input)

    async def _async_step_select_station(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Handle a nearby station selection."""
        if user_input is not None and user_input.get(CONF_REFINE_SEARCH):
            return await self._async_return_to_search_step()
        candidates = self._nearby_candidates
        if not candidates:
            return await self._async_return_to_search_step()

        errors: dict[str, str] = {}
        description_placeholders = self._selection_placeholders()
        configured_ids = self._configured_station_ids()
        candidate_ids = {candidate.station_id for candidate in candidates}
        available_candidates = tuple(
            candidate for candidate in candidates if candidate.station_id not in configured_ids
        )
        available_ids = {candidate.station_id for candidate in available_candidates}
        if not available_candidates:
            result = await self._async_return_to_search_step()
            result["errors"] = {"base": "all_stations_configured"}
            return result

        selected_ids: list[str] = []
        if user_input is not None:
            try:
                selected_value = user_input.get(CONF_STATION_ID, [])
                selected_ids = self._deduplicate_station_ids(selected_value)
                if (
                    not selected_ids
                    or not set(selected_ids) <= candidate_ids
                    or (not self._is_multiple_selection() and len(selected_ids) != 1)
                ):
                    raise InvalidStation("Station is not in the current nearby results")

                new_selected_ids = [
                    station_id for station_id in selected_ids if station_id not in configured_ids
                ]
                if not new_selected_ids:
                    errors["base"] = "already_configured"
                else:
                    station_info: dict[str, dict[str, Any]] = {}
                    for station_id in new_selected_ids:
                        try:
                            station_info[station_id] = await _validate_station(
                                self.hass, station_id
                            )
                        except (InvalidStation, CannotConnect) as err:
                            if len(selected_ids) > 1:
                                failed_candidate = next(
                                    candidate
                                    for candidate in candidates
                                    if candidate.station_id == station_id
                                )
                                self._failed_station = failed_candidate.name
                                self._failed_station_id = station_id
                                description_placeholders.update(
                                    {
                                        "failed_station": self._failed_station,
                                        "failed_station_id": station_id,
                                    }
                                )
                                errors["base"] = "station_validation_failed"
                            elif isinstance(err, InvalidStation):
                                errors["base"] = "invalid_station"
                            elif isinstance(err, RateLimited):
                                errors["base"] = "rate_limited"
                            else:
                                errors["base"] = "cannot_connect"
                            if isinstance(err, InvalidStation):
                                self._nearby_candidates = tuple(
                                    candidate
                                    for candidate in candidates
                                    if candidate.station_id != station_id
                                )
                                available_candidates = tuple(
                                    candidate
                                    for candidate in available_candidates
                                    if candidate.station_id != station_id
                                )
                                available_ids.discard(station_id)
                            _LOGGER.warning(
                                "Unable to validate selected station %s: %s", station_id, err
                            )
                            break
                    else:
                        return await self._async_confirm_selection(station_info, "select_station")
            except InvalidStation:
                errors["base"] = "invalid_station"
            except RateLimited:
                errors["base"] = "rate_limited"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except (TypeError, ValueError) as err:
                _LOGGER.exception("Unexpected nearby station selection error: %s", err)
                errors["base"] = "unknown"

        if not available_candidates:
            result = await self._async_return_to_search_step()
            result["errors"] = errors
            return result

        options = [
            SelectOptionDict(
                value=candidate.station_id,
                label=self._format_candidate_label(candidate),
            )
            for candidate in available_candidates
        ]
        description_placeholders.update(
            {
                "shown_count": str(len(available_candidates)),
                "failed_station": self._failed_station,
                "failed_station_id": self._failed_station_id,
            }
        )
        return self.async_show_form(
            step_id="select_station",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Optional(CONF_STATION_ID): SelectSelector(
                            SelectSelectorConfig(
                                options=options, multiple=self._is_multiple_selection()
                            )
                        ),
                        vol.Optional(CONF_REFINE_SEARCH, default=False): BooleanSelector(),
                    }
                ),
                {
                    CONF_STATION_ID: (
                        [station_id for station_id in selected_ids if station_id in available_ids]
                        if self._is_multiple_selection()
                        else selected_ids[0]
                        if selected_ids and selected_ids[0] in available_ids
                        else None
                    )
                }
                if user_input is not None
                else None,
            ),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    @staticmethod
    def _deduplicate_station_ids(selected_value: Any) -> list[str]:
        """Normalize a selector value and preserve its first-seen order."""
        raw_ids = [selected_value] if isinstance(selected_value, str) else selected_value
        selected_ids: list[str] = []
        seen: set[str] = set()
        for station_id in raw_ids:
            normalized_id = str(station_id)
            if normalized_id not in seen:
                seen.add(normalized_id)
                selected_ids.append(normalized_id)
        return selected_ids

    async def _async_return_to_search_step(self) -> ResultT:
        """Return to the known search step without dynamic method dispatch."""
        search_steps = {
            "home": self.async_step_home,
            "coordinates": self.async_step_coordinates,
            "zone": self.async_step_zone,
            "area": self.async_step_area,
        }
        return await search_steps.get(self._search_step_id, self.async_step_home)()

    def _selection_placeholders(self) -> dict[str, str]:
        """Build selection description values for the current search."""
        configured_ids = self._configured_station_ids()
        return {
            "registry_updated": self._registry_updated,
            "configured_count": str(
                sum(candidate.station_id in configured_ids for candidate in self._nearby_candidates)
            ),
            "result_count": str(len(self._nearby_candidates)),
            "total_matches": str(
                self._total_matches
                if self._total_matches is not None
                else len(self._nearby_candidates)
            ),
            "result_limit": str(self._result_limit),
        }

    @staticmethod
    def _format_candidate_label(candidate: StationCandidate) -> str:
        """Build a compact, accessible label for a station choice."""
        prefix = ""
        if candidate.distance_km is not None:
            distance = (
                f"{candidate.distance_km:.1f}"
                if candidate.distance_km < 10
                else f"{candidate.distance_km:.0f}"
            )
            prefix = f"{distance} km · "
        parts = [candidate.name]
        if candidate.brand and candidate.brand.casefold() not in candidate.name.casefold():
            parts.append(candidate.brand)
        if candidate.station_type:
            parts.append(candidate.station_type)
        area = ", ".join(value for value in (candidate.municipality, candidate.province) if value)
        location = ", ".join(value for value in (candidate.address, area) if value)
        if location:
            parts.append(location)
        return prefix + " · ".join([*parts, f"ID {candidate.station_id}"])


class OsservaprezziCarburantiConfigFlow(
    _StationDiscoveryMixin[ConfigFlowContext, ConfigFlowResult, str],
    config_entries.ConfigFlow,
    domain=DOMAIN,
):
    """Handle the config flow for Osservaprezzi Carburanti."""

    VERSION = 3
    _multiple_selection = True

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> OsservaprezziOptionsFlow:
        """Return the hub options flow."""
        return OsservaprezziOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls,
        config_entry: OsservaprezziConfigEntry,
    ) -> dict[str, type[config_entries.ConfigSubentryFlow]]:
        """Return the supported station subentry flow."""
        return {SUBENTRY_TYPE_STATION: StationSubentryFlow}

    def _configured_station_ids(self) -> set[str]:
        return set()

    async def _async_create_selected_stations(
        self,
        station_ids: list[str],
        station_info: dict[str, dict[str, Any]],
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(HUB_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        for station_id in station_ids:
            _cache_selection(self.hass, station_id, station_info[station_id])
        return self.async_create_entry(
            title="Osservaprezzi Carburanti",
            data={},
            subentries=[
                config_entries.ConfigSubentryData(
                    data={CONF_STATION_ID: station_id},
                    subentry_type=SUBENTRY_TYPE_STATION,
                    title=station_info[station_id]["name"],
                    unique_id=station_id,
                )
                for station_id in station_ids
            ],
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Offer local discovery or manual station ID setup."""
        await self.async_set_unique_id(HUB_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        if user_input is not None and CONF_STATION_ID in user_input:
            return await self._handle_station_input(user_input, "station_id")
        return self.async_show_menu(
            step_id="user",
            menu_options=DISCOVERY_STEPS,
        )


class OsservaprezziOptionsFlow(config_entries.OptionsFlow):
    """Configure station defaults and the Market Summary on the hub."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show or save the hub options."""
        entry = cast("OsservaprezziConfigEntry", self.config_entry)
        current = entry.options
        current_cron = current.get(CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION)
        current_schedule = next(
            (key for key, cron in REFRESH_SCHEDULES.items() if cron == current_cron), "custom"
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            form_input = _flatten_section(user_input, CONF_MARKET_SUMMARY)
            schedule = form_input[CONF_REFRESH_SCHEDULE]
            try:
                stale_hours = int(form_input[CONF_PRICE_STALE_HOURS])
            except TypeError, ValueError:
                stale_hours = 0
            if stale_hours not in PRICE_STALE_HOUR_OPTIONS:
                errors[CONF_PRICE_STALE_HOURS] = "invalid_stale_hours"
            if schedule != "custom" and schedule not in REFRESH_SCHEDULES:
                errors[CONF_REFRESH_SCHEDULE] = "invalid_schedule"
            if not valid_custom_holidays(form_input.get(CONF_CUSTOM_HOLIDAYS, ())):
                errors[CONF_CUSTOM_HOLIDAYS] = "invalid_custom_holidays"
            if not errors:
                self._hub_options = {
                    **current,
                    **{
                        key: value
                        for key, value in form_input.items()
                        if key != CONF_REFRESH_SCHEDULE
                    },
                    CONF_PRICE_STALE_HOURS: stale_hours,
                    CONF_TRACKED_SERVICE_MODES: [
                        normalize_service_mode(mode)
                        for mode in form_input.get(CONF_TRACKED_SERVICE_MODES) or []
                    ],
                }
                if CONF_PRICE_HISTORY_DAYS in form_input:
                    self._hub_options[CONF_PRICE_HISTORY_DAYS] = int(
                        form_input[CONF_PRICE_HISTORY_DAYS]
                    )
                for key in (CONF_DEFAULT_REFUEL_QUANTITY, CONF_DEFAULT_CONSUMPTION):
                    if key not in form_input:
                        self._hub_options.pop(key, None)
                for key in (CONF_TRACKED_FUELS, CONF_MARKET_SUMMARY_FUELS):
                    if key in self._hub_options:
                        self._hub_options[key] = _normalize_fuel_list(
                            self._hub_options[key] or [],
                            require_slug=key == CONF_MARKET_SUMMARY_FUELS,
                        )
                if schedule == "custom":
                    return await self.async_step_custom_cron()
                return self._save_schedule(REFRESH_SCHEDULES[schedule])

        runtime = getattr(entry, "runtime_data", None)
        stations = runtime.stations.values() if runtime is not None else ()
        tracked_fuels = current.get(CONF_TRACKED_FUELS, [])

        def field(key: str, default: Any) -> vol.Required:
            return vol.Required(key, default=current.get(key, default))

        schema = vol.Schema(
            {
                vol.Required(CONF_REFRESH_SCHEDULE, default=current_schedule): SelectSelector(
                    SelectSelectorConfig(
                        options=[*REFRESH_SCHEDULES, "custom"],
                        translation_key="refresh_schedule",
                    )
                ),
                vol.Required(
                    CONF_PRICE_STALE_HOURS,
                    default=str(current.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS)),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[str(hours) for hours in PRICE_STALE_HOUR_OPTIONS],
                        translation_key="price_stale_hours",
                    )
                ),
                vol.Optional(CONF_TRACKED_FUELS, default=tracked_fuels): SelectSelector(
                    SelectSelectorConfig(
                        options=_fuel_options(tracked_fuels, stations),
                        multiple=True,
                        custom_value=True,
                    )
                ),
                vol.Optional(
                    CONF_TRACKED_SERVICE_MODES,
                    default=[
                        normalize_service_mode(mode)
                        for mode in current.get(CONF_TRACKED_SERVICE_MODES, [])
                    ],
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[ServiceMode.SELF.value, ServiceMode.SERVED.value],
                        multiple=True,
                        translation_key="service_mode",
                    )
                ),
                **_section_fields(
                    CONF_MARKET_SUMMARY,
                    {
                        field(
                            CONF_MARKET_SUMMARY_ENABLED, DEFAULT_MARKET_SUMMARY_ENABLED
                        ): BooleanSelector(),
                        vol.Optional(
                            CONF_MARKET_SUMMARY_FUELS,
                            default=current.get(CONF_MARKET_SUMMARY_FUELS, []),
                        ): SelectSelector(
                            SelectSelectorConfig(
                                options=_fuel_options(
                                    current.get(CONF_MARKET_SUMMARY_FUELS, []), stations
                                ),
                                multiple=True,
                                custom_value=True,
                            )
                        ),
                        field(
                            CONF_MARKET_SUMMARY_SERVICE_MODE, DEFAULT_MARKET_SUMMARY_SERVICE_MODE
                        ): SelectSelector(
                            SelectSelectorConfig(
                                options=[mode.value for mode in ServiceMode],
                                translation_key="service_mode",
                            )
                        ),
                        field(
                            CONF_MARKET_SUMMARY_EXCLUDE_STALE, DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE
                        ): BooleanSelector(),
                        field(
                            CONF_MARKET_SUMMARY_EXCLUDE_SUSPECT,
                            DEFAULT_MARKET_SUMMARY_EXCLUDE_SUSPECT,
                        ): BooleanSelector(),
                        field(
                            CONF_MARKET_SUMMARY_ONLY_OPEN, DEFAULT_MARKET_SUMMARY_ONLY_OPEN
                        ): BooleanSelector(),
                        vol.Optional(
                            CONF_MARKET_SUMMARY_STATION_TYPE,
                            default=current.get(CONF_MARKET_SUMMARY_STATION_TYPE, ""),
                        ): TextSelector(),
                        vol.Optional(
                            CONF_MARKET_SUMMARY_AREAS,
                            default=current.get(CONF_MARKET_SUMMARY_AREAS, []),
                        ): AreaSelector({"multiple": True}),
                        vol.Optional(
                            CONF_MARKET_SUMMARY_LABELS,
                            default=current.get(CONF_MARKET_SUMMARY_LABELS, []),
                        ): LabelSelector({"multiple": True}),
                    },
                ),
                vol.Optional(
                    CONF_CUSTOM_HOLIDAYS, default=current.get(CONF_CUSTOM_HOLIDAYS, [])
                ): TextSelector({"multiple": True}),
                vol.Required(
                    CONF_PRICE_HISTORY_DAYS,
                    default=str(current.get(CONF_PRICE_HISTORY_DAYS, DEFAULT_PRICE_HISTORY_DAYS)),
                ): SelectSelector(
                    SelectSelectorConfig(options=[str(days) for days in PRICE_HISTORY_DAY_OPTIONS])
                ),
                **{
                    vol.Optional(key): NumberSelector(
                        NumberSelectorConfig(min=0, step="any", mode=NumberSelectorMode.BOX)
                    )
                    for key in (CONF_DEFAULT_REFUEL_QUANTITY, CONF_DEFAULT_CONSUMPTION)
                },
            }
        )
        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or dict(current)),
            description_placeholders={"next_run": _next_run(current_cron)},
        )

    async def async_step_custom_cron(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate a custom schedule before saving the hub options."""
        current_cron = self.config_entry.options.get(CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION)
        cron, errors, placeholders = _custom_cron_form(current_cron, user_input)
        if cron is not None:
            return self._save_schedule(cron)
        return self.async_show_form(
            step_id="custom_cron",
            data_schema=self.add_suggested_values_to_schema(
                _custom_cron_schema(current_cron),
                {**user_input, CONF_PREVIEW_CRON: False} if user_input is not None else None,
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    def _save_schedule(self, cron: str) -> ConfigFlowResult:
        return self.async_create_entry(
            title="", data={**self._hub_options, CONF_CRON_EXPRESSION: cron}
        )


def _cache_selection(hass: HomeAssistant, station_id: str, info: dict[str, Any]) -> None:
    if "payload" in info:
        cache_validated_station(hass, station_id, info["payload"], info["validated_at"])


def _replacement_settings(
    subentry: config_entries.ConfigSubentry, station_id: str, name: str
) -> dict[str, Any]:
    """Preserve the alias and remember the public name of the replacement."""
    data = {**subentry.data, CONF_STATION_ID: station_id}
    if CONF_CUSTOM_NAME in data:
        data[CONF_REGISTRY_NAME] = name
    return data


class StationSubentryFlow(
    _StationDiscoveryMixin[SubentryFlowContext, SubentryFlowResult, tuple[str, str]],
    config_entries.ConfigSubentryFlow,
):
    """Discover, add and reconfigure a station on the hub."""

    def _is_multiple_selection(self) -> bool:
        """Allow adding several stations at once, but only one when reconfiguring."""
        return self.context.get("source") != config_entries.SOURCE_RECONFIGURE

    def _configured_station_ids(self) -> set[str]:
        return {
            str(subentry.data.get(CONF_STATION_ID, ""))
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == SUBENTRY_TYPE_STATION
        }

    async def _async_create_selected_stations(
        self,
        station_ids: list[str],
        station_info: dict[str, dict[str, Any]],
    ) -> SubentryFlowResult:
        configured = self._configured_station_ids()
        station_ids = [station_id for station_id in station_ids if station_id not in configured]
        if not station_ids:
            return self.async_abort(reason="already_configured")
        station_id = station_ids[0]
        name = station_info[station_id]["name"]
        if self.context.get("source") == config_entries.SOURCE_RECONFIGURE:
            subentry = self._get_reconfigure_subentry()
            result = self.async_update_and_abort(
                self._get_entry(),
                subentry,
                title=subentry.data.get(CONF_CUSTOM_NAME) or name,
                unique_id=station_id,
                data=_replacement_settings(subentry, station_id, name),
            )
            _cache_selection(self.hass, station_id, station_info[station_id])
            issue_registry.async_delete_issue(
                self.hass, DOMAIN, f"station_not_found_{subentry.subentry_id}"
            )
            return result
        result = self.async_create_entry(
            title=name,
            data={CONF_STATION_ID: station_id},
            unique_id=station_id,
        )
        entry = self._get_entry()
        for additional_id in station_ids[1:]:
            self.hass.config_entries.async_add_subentry(
                entry,
                config_entries.ConfigSubentry(
                    data=MappingProxyType({CONF_STATION_ID: additional_id}),
                    subentry_type=SUBENTRY_TYPE_STATION,
                    title=station_info[additional_id]["name"],
                    unique_id=additional_id,
                ),
            )
        for selected_id in station_ids:
            _cache_selection(self.hass, selected_id, station_info[selected_id])
        return result

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Offer discovery and manual entry for a new station."""
        if user_input is not None and CONF_STATION_ID in user_input:
            return await self._handle_station_input(user_input, "station_id")
        return self.async_show_menu(step_id="user", menu_options=DISCOVERY_STEPS)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Offer station settings and station replacement."""
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["station_settings", "change_station"]
        )

    async def async_step_change_station(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Find a replacement using the station discovery flow."""
        return self.async_show_menu(step_id="change_station", menu_options=DISCOVERY_STEPS)

    async def async_step_station_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose a refresh schedule and which prices to track."""
        hub_options = self._get_entry().options
        subentry = self._get_reconfigure_subentry()
        current = {**hub_options, **subentry.data}
        has_overrides = not STATION_DEFAULTS.keys().isdisjoint(subentry.data)
        current_cron = current.get(CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION)
        current_schedule = next(
            (key for key, cron in REFRESH_SCHEDULES.items() if cron == current_cron), "custom"
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            self._custom_name = str(
                user_input.get(CONF_CUSTOM_NAME, subentry.data.get(CONF_CUSTOM_NAME, "")) or ""
            ).strip()
            if user_input.get(CONF_RESET_TO_HUB_DEFAULTS):
                return self._save_station_settings({})
            schedule = user_input[CONF_REFRESH_SCHEDULE]
            try:
                stale_hours = int(user_input[CONF_PRICE_STALE_HOURS])
            except TypeError, ValueError:
                stale_hours = 0
            if stale_hours not in PRICE_STALE_HOUR_OPTIONS:
                errors[CONF_PRICE_STALE_HOURS] = "invalid_stale_hours"
            if schedule != "custom" and schedule not in REFRESH_SCHEDULES:
                errors[CONF_REFRESH_SCHEDULE] = "invalid_schedule"
            if not valid_custom_holidays(user_input.get(CONF_CUSTOM_HOLIDAYS, ())):
                errors[CONF_CUSTOM_HOLIDAYS] = "invalid_custom_holidays"
            if not errors:
                self._station_settings = {
                    CONF_CUSTOM_HOLIDAYS: user_input.get(CONF_CUSTOM_HOLIDAYS, []),
                    CONF_PRICE_STALE_HOURS: stale_hours,
                    CONF_TRACKED_FUELS: _normalize_fuel_list(
                        user_input.get(CONF_TRACKED_FUELS) or []
                    ),
                    CONF_TRACKED_SERVICE_MODES: [
                        normalize_service_mode(mode)
                        for mode in user_input.get(CONF_TRACKED_SERVICE_MODES) or []
                    ],
                }
                if schedule == "custom":
                    return await self.async_step_custom_cron()
                return self._save_schedule(REFRESH_SCHEDULES[schedule])

        tracked_fuels = current.get(CONF_TRACKED_FUELS, [])
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_CUSTOM_NAME, default=subentry.data.get(CONF_CUSTOM_NAME, "")
                ): str,
                **(
                    {vol.Optional(CONF_RESET_TO_HUB_DEFAULTS, default=False): BooleanSelector()}
                    if has_overrides
                    else {}
                ),
                vol.Required(CONF_REFRESH_SCHEDULE, default=current_schedule): SelectSelector(
                    SelectSelectorConfig(
                        options=[*REFRESH_SCHEDULES, "custom"],
                        translation_key="refresh_schedule",
                    )
                ),
                vol.Required(
                    CONF_PRICE_STALE_HOURS,
                    default=str(current.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS)),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[str(h) for h in PRICE_STALE_HOUR_OPTIONS],
                        translation_key="price_stale_hours",
                    )
                ),
                vol.Optional(CONF_TRACKED_FUELS, default=tracked_fuels): SelectSelector(
                    SelectSelectorConfig(
                        options=self._fuel_options(tracked_fuels), multiple=True, custom_value=True
                    )
                ),
                vol.Optional(
                    CONF_CUSTOM_HOLIDAYS,
                    default=self._get_reconfigure_subentry().data.get(CONF_CUSTOM_HOLIDAYS, []),
                ): TextSelector({"multiple": True}),
                vol.Optional(
                    CONF_TRACKED_SERVICE_MODES,
                    default=[
                        normalize_service_mode(mode)
                        for mode in current.get(CONF_TRACKED_SERVICE_MODES, [])
                    ],
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[ServiceMode.SELF.value, ServiceMode.SERVED.value],
                        multiple=True,
                        translation_key="service_mode",
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="station_settings_overrides" if has_overrides else "station_settings",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"next_run": _next_run(current_cron)},
        )

    async def async_step_station_settings_overrides(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Handle the settings form shown for stations with overrides."""
        return await self.async_step_station_settings(user_input)

    async def async_step_custom_cron(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Validate a custom schedule before saving the station settings."""
        hub_options = self._get_entry().options
        current = {**hub_options, **self._get_reconfigure_subentry().data}
        current_cron = current.get(CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION)
        cron, errors, placeholders = _custom_cron_form(current_cron, user_input)
        if cron is not None:
            return self._save_schedule(cron)
        return self.async_show_form(
            step_id="custom_cron",
            data_schema=self.add_suggested_values_to_schema(
                _custom_cron_schema(current_cron),
                {**user_input, CONF_PREVIEW_CRON: False} if user_input is not None else None,
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    def _save_schedule(self, cron: str) -> SubentryFlowResult:
        return self._save_station_settings({**self._station_settings, CONF_CRON_EXPRESSION: cron})

    def _save_station_settings(self, settings: dict[str, Any]) -> SubentryFlowResult:
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        custom_holidays = settings.pop(CONF_CUSTOM_HOLIDAYS, None)
        data = {
            key: value
            for key, value in subentry.data.items()
            if key not in STATION_DEFAULTS and key != CONF_CUSTOM_HOLIDAYS
        }
        if custom_holidays:
            data[CONF_CUSTOM_HOLIDAYS] = custom_holidays
        for key, value in settings.items():
            hub_value = entry.options.get(key, STATION_DEFAULTS[key])
            if key == CONF_TRACKED_FUELS:
                differs = {item.strip().casefold() for item in value if item.strip()} != {
                    item.strip().casefold() for item in hub_value if item.strip()
                }
            elif key == CONF_TRACKED_SERVICE_MODES:
                differs = {normalize_service_mode(item) for item in value} != {
                    normalize_service_mode(item) for item in hub_value
                }
            else:
                differs = value != hub_value
            if differs:
                data[key] = value
        public_name = data.pop(CONF_REGISTRY_NAME, subentry.title)
        data.pop(CONF_CUSTOM_NAME, None)
        if self._custom_name:
            data[CONF_CUSTOM_NAME] = self._custom_name
            data[CONF_REGISTRY_NAME] = public_name
        return self.async_update_and_abort(
            entry, subentry, title=self._custom_name or public_name, data=data
        )

    def _fuel_options(self, tracked_fuels: list[str]) -> list[str]:
        """Combine common fuels, current prices and the saved selection."""
        subentry = self._get_reconfigure_subentry()
        runtime = getattr(self._get_entry(), "runtime_data", None)
        station = runtime.stations.get(subentry.subentry_id) if runtime is not None else None
        return _fuel_options(tracked_fuels, (station,) if station is not None else ())
