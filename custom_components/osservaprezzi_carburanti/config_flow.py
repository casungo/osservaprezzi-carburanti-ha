from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from homeassistant import config_entries
from homeassistant.config_entries import (
    ConfigFlowContext,
    ConfigFlowResult,
    SubentryFlowContext,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers import issue_registry
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectSelector,
    SelectSelectorConfig,
)
from homeassistant.util import dt as dt_util  # noqa: F401 - compatibility export

from .api import fetch_station_data as fetch_station_data
from .const import (
    CONF_CRON_EXPRESSION,
    CONF_MARKET_SUMMARY_ENABLED,
    CONF_MARKET_SUMMARY_EXCLUDE_STALE,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_MARKET_SUMMARY_SERVICE_MODE,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_MARKET_SUMMARY_ENABLED,
    DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE,
    DEFAULT_MARKET_SUMMARY_SERVICE_MODE,
    DOMAIN,
    HUB_UNIQUE_ID,
    MARKET_SUMMARY_FUELS,
    SUBENTRY_TYPE_STATION,
    ServiceMode,
)
from .cron_helper import CronSimError, get_next_run_time, validate_cron_expression
from .csv_manager import get_shared_csv_manager as get_shared_csv_manager
from .data_helpers import (
    fuel_display_name,
    market_fuel_slug,
    normalize_service_mode,
    parse_fuel_key,
)
from .discovery import find_nearby_stations as find_nearby_stations
from .discovery import find_stations_by_area as find_stations_by_area
from .flow_discovery import (
    CONF_LATITUDE as CONF_LATITUDE,
)
from .flow_discovery import (
    CONF_LONGITUDE as CONF_LONGITUDE,
)
from .flow_discovery import (
    CONF_MUNICIPALITY as CONF_MUNICIPALITY,
)
from .flow_discovery import (
    CONF_PROVINCE as CONF_PROVINCE,
)
from .flow_discovery import (
    CONF_RADIUS_KM as CONF_RADIUS_KM,
)
from .flow_discovery import (
    CONF_RESULT_LIMIT as CONF_RESULT_LIMIT,
)
from .flow_discovery import (
    CONF_STATION_TYPE as CONF_STATION_TYPE,
)
from .flow_discovery import (
    CONF_TEXT_FILTER as CONF_TEXT_FILTER,
)
from .flow_discovery import (
    DEFAULT_RADIUS_KM as DEFAULT_RADIUS_KM,
)
from .flow_discovery import (
    DEFAULT_RESULT_LIMIT as DEFAULT_RESULT_LIMIT,
)
from .flow_discovery import (
    DISCOVERY_STEPS,
    _StationDiscoveryMixin,
)
from .flow_discovery import (
    MAX_RADIUS_KM as MAX_RADIUS_KM,
)
from .flow_discovery import (
    MAX_RESULT_LIMIT as MAX_RESULT_LIMIT,
)
from .flow_discovery import (
    CannotConnect as CannotConnect,
)
from .flow_discovery import (
    InvalidStation as InvalidStation,
)
from .flow_discovery import (
    RateLimited as RateLimited,
)
from .flow_discovery import (
    _validate_station as _validate_station,
)
from .flow_schedule import (
    CONF_REFRESH_SCHEDULE as CONF_REFRESH_SCHEDULE,
)
from .flow_schedule import (
    REFRESH_SCHEDULES,
    _format_datetime,
    custom_cron_form,
    schedule_options,
    validate_schedule_options,
)
from .options_helpers import effective_station_options
from .schema import flow_schema as vol

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .runtime import OsservaprezziConfigEntry, StationRuntimeData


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
        fuel_display_name(parse_fuel_key(key)[0])
        for station in stations
        for key in (station.coordinator.data or {}).get("fuels", {})
    )
    options: dict[str, str] = {}
    for fuel in (*tracked_fuels, *MARKET_SUMMARY_FUELS.values(), *reported_fuels):
        options.setdefault(fuel.casefold(), fuel)
    return list(options.values())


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
        station_options = effective_station_options(entry)
        current_cron = station_options.cron_expression
        errors: dict[str, str] = {}
        if user_input is not None:
            schedule, stale_hours, errors = validate_schedule_options(user_input)
            if not errors:
                self._hub_options = {
                    **current,
                    **{
                        key: value
                        for key, value in user_input.items()
                        if key != CONF_REFRESH_SCHEDULE
                    },
                    CONF_PRICE_STALE_HOURS: stale_hours,
                    CONF_TRACKED_SERVICE_MODES: [
                        normalize_service_mode(mode)
                        for mode in user_input.get(CONF_TRACKED_SERVICE_MODES) or []
                    ],
                }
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
        tracked_fuels = station_options.tracked_fuels

        def field(key: str, default: Any) -> vol.Required:
            return vol.Required(key, default=current.get(key, default))

        schema = vol.Schema(
            {
                **schedule_options(station_options, _fuel_options(tracked_fuels, stations)),
                field(
                    CONF_MARKET_SUMMARY_ENABLED, DEFAULT_MARKET_SUMMARY_ENABLED
                ): BooleanSelector(),
                vol.Optional(
                    CONF_MARKET_SUMMARY_FUELS, default=current.get(CONF_MARKET_SUMMARY_FUELS, [])
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=_fuel_options(current.get(CONF_MARKET_SUMMARY_FUELS, []), stations),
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
            }
        )
        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            description_placeholders={"next_run": _next_run(current_cron)},
        )

    async def async_step_custom_cron(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate a custom schedule before saving the hub options."""
        current_cron = effective_station_options(self.config_entry).cron_expression
        cron, schema, errors = custom_cron_form(user_input, current_cron, validate_cron_expression)
        if cron is not None:
            return self._save_schedule(cron)
        return self.async_show_form(
            step_id="custom_cron",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"next_run": _next_run(current_cron)},
        )

    def _save_schedule(self, cron: str) -> ConfigFlowResult:
        return self.async_create_entry(
            title="", data={**self._hub_options, CONF_CRON_EXPRESSION: cron}
        )


class StationSubentryFlow(
    _StationDiscoveryMixin[SubentryFlowContext, SubentryFlowResult, tuple[str, str]],
    config_entries.ConfigSubentryFlow,
):
    """Discover, add and reconfigure a station on the hub."""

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
        station_id = station_ids[0]
        if station_id in self._configured_station_ids():
            return self.async_abort(reason="already_configured")
        if self.context.get("source") == config_entries.SOURCE_RECONFIGURE:
            subentry = self._get_reconfigure_subentry()
            result = self.async_update_and_abort(
                self._get_entry(),
                subentry,
                title=station_info[station_id]["name"],
                unique_id=station_id,
                data_updates={CONF_STATION_ID: station_id},
            )
            issue_registry.async_delete_issue(
                self.hass, DOMAIN, f"station_not_found_{subentry.subentry_id}"
            )
            return result
        return self.async_create_entry(
            title=station_info[station_id]["name"],
            data={CONF_STATION_ID: station_id},
            unique_id=station_id,
        )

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
        station_options = effective_station_options(
            self._get_entry(), self._get_reconfigure_subentry()
        )
        current_cron = station_options.cron_expression
        errors: dict[str, str] = {}
        if user_input is not None:
            schedule, stale_hours, errors = validate_schedule_options(user_input)
            if not errors:
                self._station_settings = {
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

        tracked_fuels = station_options.tracked_fuels
        schema = vol.Schema(schedule_options(station_options, self._fuel_options(tracked_fuels)))
        return self.async_show_form(
            step_id="station_settings",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"next_run": _next_run(current_cron)},
        )

    async def async_step_custom_cron(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Validate a custom schedule before saving the station settings."""
        current_cron = effective_station_options(
            self._get_entry(), self._get_reconfigure_subentry()
        ).cron_expression
        cron, schema, errors = custom_cron_form(user_input, current_cron, validate_cron_expression)
        if cron is not None:
            return self._save_schedule(cron)
        return self.async_show_form(
            step_id="custom_cron",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"next_run": _next_run(current_cron)},
        )

    def _save_schedule(self, cron: str) -> SubentryFlowResult:
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        hub_options = effective_station_options(entry)
        defaults = {
            CONF_CRON_EXPRESSION: hub_options.cron_expression,
            CONF_PRICE_STALE_HOURS: hub_options.stale_hours,
            CONF_TRACKED_FUELS: hub_options.tracked_fuels,
            CONF_TRACKED_SERVICE_MODES: hub_options.tracked_service_modes,
        }
        settings: dict[str, Any] = {**self._station_settings, CONF_CRON_EXPRESSION: cron}
        data = {key: value for key, value in subentry.data.items() if key not in defaults}
        for key, value in settings.items():
            if key == CONF_TRACKED_FUELS:
                hub_fuels = hub_options.tracked_fuels
                differs = {item.strip().casefold() for item in value if item.strip()} != {
                    item.strip().casefold() for item in hub_fuels if item.strip()
                }
            elif key == CONF_TRACKED_SERVICE_MODES:
                hub_modes = hub_options.tracked_service_modes
                differs = {normalize_service_mode(item) for item in value} != {
                    normalize_service_mode(item) for item in hub_modes
                }
            else:
                differs = value != defaults[key]
            if differs:
                data[key] = value
        return self.async_update_and_abort(entry, subentry, data=data)

    def _fuel_options(self, tracked_fuels: list[str]) -> list[str]:
        """Combine common fuels, current prices and the saved selection."""
        subentry = self._get_reconfigure_subentry()
        runtime = getattr(self._get_entry(), "runtime_data", None)
        station = runtime.stations.get(subentry.subentry_id) if runtime is not None else None
        return _fuel_options(tracked_fuels, (station,) if station is not None else ())
