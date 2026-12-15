"""Station discovery and upstream validation for setup and reconfiguration."""

from __future__ import annotations

import logging
from abc import abstractmethod
from functools import partial
from math import isfinite
from typing import TYPE_CHECKING, Any, cast

import aiohttp

from homeassistant.data_entry_flow import FlowContext, FlowHandler, FlowResult
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    LocationSelector,
    LocationSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from .api import INTERACTIVE_MAX_WAIT_SECONDS, fetch_station_data
from .const import (
    CONF_STATION_ID,
)
from .csv_manager import RegistrySnapshot, RegistryUnavailableError, get_shared_csv_manager
from .data_helpers import (
    as_coordinate,
    parse_coordinate,
)
from .discovery import StationCandidate, find_nearby_stations, find_stations_by_area
from .flow_schedule import _format_datetime
from .schema import flow_schema as vol

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

CONF_RADIUS_KM = "radius_km"
CONF_LATITUDE = "latitude"
CONF_LONGITUDE = "longitude"
CONF_MUNICIPALITY = "municipality"
CONF_PROVINCE = "province"
CONF_TEXT_FILTER = "text_filter"
CONF_STATION_TYPE = "station_type"
CONF_RESULT_LIMIT = "result_limit"
DEFAULT_RADIUS_KM = 5
DEFAULT_RESULT_LIMIT = 20
MAX_RADIUS_KM = 200
MAX_RESULT_LIMIT = 100
DISCOVERY_STEPS = ["home", "coordinates", "zone", "area", "station_id"]


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class RateLimited(CannotConnect):
    """Error to indicate that the upstream service rate-limited the request."""


class InvalidStation(HomeAssistantError):
    """Error to indicate there is an invalid station."""


async def _validate_station(hass: HomeAssistant, station_id: str) -> dict[str, Any]:
    """Validate the station_id by making an API call."""
    normalized_station_id = station_id.strip()
    if not normalized_station_id:
        raise InvalidStation("Station ID is empty")

    try:
        data = await fetch_station_data(
            hass, normalized_station_id, max_wait=INTERACTIVE_MAX_WAIT_SECONDS
        )
        if not data.get("id") or not data.get("name"):
            raise InvalidStation("Invalid station data received")
        return {"name": data["name"]}
    except aiohttp.ClientResponseError as err:
        if err.status == 404:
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

    def __init__(self) -> None:
        """Keep search suggestions only for the lifetime of this flow."""
        super().__init__()
        self._search_inputs: dict[str, dict[str, Any]] = {}
        self._nearby_candidates: tuple[StationCandidate, ...] = ()
        self._registry_updated = "—"
        self._search_step_id = "home"
        self._result_limit = DEFAULT_RESULT_LIMIT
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
        normalized = station_id.strip()
        if normalized in self._configured_station_ids():
            return self.async_abort(reason="already_configured")
        station_info = station_info or await _validate_station(self.hass, normalized)
        return await self._async_create_selected_stations([normalized], {normalized: station_info})

    async def _handle_station_input(
        self, user_input: dict[str, Any] | None, step_id: str
    ) -> ResultT:
        """Handle station ID input for any config flow step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                station_id = str(user_input.get(CONF_STATION_ID, ""))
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
            **self._common_search_fields(),
        }
        return self.async_show_form(
            step_id="coordinates",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), suggested),
            errors=errors,
        )

    async def async_step_zone(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Find stations near a Home Assistant zone."""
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
                        vol.Required("zone"): EntitySelector(EntitySelectorConfig(domain="zone")),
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
            try:
                snapshot = await get_shared_csv_manager(self.hass).async_ensure_registry(
                    allow_stale=True
                )
                limit, text_filter, station_type = self._search_filters(user_input)
                candidates = await self.hass.async_add_executor_job(
                    partial(
                        find_stations_by_area,
                        snapshot.stations,
                        municipality=str(user_input[CONF_MUNICIPALITY]),
                        province=str(user_input.get(CONF_PROVINCE) or ""),
                        text_filter=text_filter,
                        station_type=station_type,
                        limit=limit,
                    )
                )
                if candidates:
                    self._store_search_results(candidates, snapshot, "area", limit)
                    return await self._async_step_select_station()
                errors["base"] = "no_stations_found"
            except RegistryUnavailableError:
                errors["base"] = "registry_unavailable"
            except (KeyError, TypeError, ValueError) as err:
                _LOGGER.exception("Unexpected area station search error: %s", err)
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="area",
            data_schema=self.add_suggested_values_to_schema(
                self._area_search_schema(),
                self._search_inputs.get("area"),
            ),
            errors=errors,
        )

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
            radius_km = float(user_input[CONF_RADIUS_KM])
            if not 0 < radius_km <= MAX_RADIUS_KM:
                raise ValueError("Nearby search radius is out of range")
            limit, text_filter, station_type = self._search_filters(user_input)
            snapshot = await get_shared_csv_manager(self.hass).async_ensure_registry(
                allow_stale=True
            )
            candidates = await self.hass.async_add_executor_job(
                partial(
                    find_nearby_stations,
                    snapshot.stations,
                    latitude=latitude,
                    longitude=longitude,
                    radius_km=radius_km,
                    limit=limit,
                    text_filter=text_filter,
                    station_type=station_type,
                )
            )
            if not candidates:
                return None, "no_stations_found"
            self._store_search_results(candidates, snapshot, source_step, limit)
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
        fields.update(self._common_search_fields())
        return vol.Schema(fields)

    def _area_search_schema(self) -> vol.Schema:
        """Build a municipality-based search schema."""
        fields: dict[Any, Any] = {
            vol.Required(CONF_MUNICIPALITY): str,
            vol.Optional(CONF_PROVINCE, default=""): str,
        }
        fields.update(self._common_search_fields())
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
    ) -> None:
        """Keep public station candidates and registry status for selection."""
        self._nearby_candidates = tuple(candidates)
        self._registry_updated = _format_datetime(snapshot.updated_at)
        self._search_step_id = source_step
        self._result_limit = result_limit

    async def async_step_select_station(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Select a station from fresh nearby results."""
        return await self._async_step_select_station(user_input)

    async def _async_step_select_station(self, user_input: dict[str, Any] | None = None) -> ResultT:
        """Handle a nearby station selection."""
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
                    or (not self._multiple_selection and len(selected_ids) != 1)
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
                        return await self._async_create_selected_stations(
                            new_selected_ids, station_info
                        )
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
                "failed_station": self._failed_station,
                "failed_station_id": self._failed_station_id,
            }
        )
        return self.async_show_form(
            step_id="select_station",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_STATION_ID): SelectSelector(
                            SelectSelectorConfig(options=options, multiple=self._multiple_selection)
                        )
                    }
                ),
                {
                    CONF_STATION_ID: (
                        [station_id for station_id in selected_ids if station_id in available_ids]
                        if self._multiple_selection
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
        suffix = f" · ID {candidate.station_id}"
        location = candidate.address or ", ".join(
            value for value in (candidate.municipality, candidate.province) if value
        )
        parts = [candidate.name]
        if location:
            parts.append(location)
        if candidate.brand and candidate.brand.casefold() not in candidate.name.casefold():
            parts.append(candidate.brand)
        if candidate.station_type:
            parts.append(candidate.station_type)
        label = prefix + " · ".join(parts) + suffix
        if len(label) <= 64:
            return label

        def shorten(value: str, budget: int) -> str:
            return value if len(value) <= budget else value[: budget - 1].rstrip() + "…"

        budget = 64 - len(prefix) - len(suffix)
        if location:
            name = shorten(candidate.name, min(18, budget // 2))
            location = shorten(location, budget - len(name) - 3)
            return prefix + name + " · " + location + suffix
        return prefix + shorten(candidate.name, budget) + suffix
