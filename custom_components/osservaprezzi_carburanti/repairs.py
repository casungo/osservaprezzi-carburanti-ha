from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.data_entry_flow import FlowContext
from homeassistant.helpers import issue_registry
from homeassistant.helpers.storage import Store

from .config_flow import (
    CONF_LATITUDE,
    CONF_LONGITUDE,
    DEFAULT_RADIUS_KM,
    DISCOVERY_STEPS,
    _cache_selection,
    _replacement_settings,
    _StationDiscoveryMixin,
)
from .const import CONF_CUSTOM_NAME, CONF_STATION_ID, DOMAIN, SUBENTRY_TYPE_STATION
from .data_helpers import as_coordinate
from .models import ProcessedPayload, ProcessedStationInfo

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.core import HomeAssistant

    from .runtime import OsservaprezziConfigEntry


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create a repair flow for a missing station."""
    details = data or {}
    return StationNotFoundRepairFlow(
        details.get("entry_id"),
        details.get("subentry_id"),
        issue_id,
        details.get("station_id"),
    )


class StationNotFoundRepairFlow(
    _StationDiscoveryMixin[FlowContext, RepairsFlowResult, str], RepairsFlow
):
    """Replace or remove a missing station subentry."""

    def __init__(
        self,
        entry_id: str | None,
        subentry_id: str | None,
        issue_id: str,
        station_id: str | None = None,
    ) -> None:
        super().__init__()
        self.entry_id = entry_id
        self.subentry_id = subentry_id or issue_id.removeprefix("station_not_found_")
        self.station_id = station_id
        self.issue_id = issue_id
        self._previous_station: ProcessedStationInfo | None = None

    def _find_station(self) -> tuple[OsservaprezziConfigEntry, ConfigSubentry] | None:
        """Resolve the hub and station from the issue metadata."""
        entries = self.hass.config_entries.async_entries(DOMAIN)
        for entry in entries:
            if self.entry_id and entry.entry_id != self.entry_id:
                continue
            for subentry in entry.subentries.values():
                if subentry.subentry_type != SUBENTRY_TYPE_STATION:
                    continue
                if subentry.subentry_id == self.subentry_id or (
                    self.station_id and str(subentry.data.get(CONF_STATION_ID)) == self.station_id
                ):
                    return entry, subentry
        return None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        """Choose how to repair the station."""
        found = self._find_station()
        if found is None:
            return self.async_create_entry(data={})
        entry, subentry = found
        self._previous_station = await self._async_previous_station(entry, subentry)
        previous = self._previous_station or {}
        location = ", ".join(
            value
            for key in ("address", "municipality", "province")
            if isinstance(value := previous.get(key), str) and value
        )
        menu_options = ["replace_station", "remove_station"]
        if self._previous_location() is not None:
            menu_options.insert(0, "near_previous_location")
        return self.async_show_menu(
            step_id="init",
            menu_options=menu_options,
            description_placeholders={
                "station": subentry.title,
                "station_id": str(subentry.data.get(CONF_STATION_ID, "")),
                "previous_location": location or "—",
            },
        )

    async def _async_previous_station(
        self, entry: OsservaprezziConfigEntry, subentry: ConfigSubentry
    ) -> ProcessedStationInfo | None:
        """Read the missing station's last known details from local storage."""
        runtime = getattr(entry, "runtime_data", None)
        station = runtime.stations.get(subentry.subentry_id) if runtime is not None else None
        payload = station.coordinator.data if station is not None else None
        if not payload:
            payload = await Store[ProcessedPayload](
                self.hass, 1, f"{DOMAIN}.{subentry.subentry_id}.data"
            ).async_load()
        info = payload.get("station_info") if isinstance(payload, dict) else None
        if isinstance(info, dict) and str(info.get("id")) == str(subentry.data[CONF_STATION_ID]):
            return cast("ProcessedStationInfo", info)
        return None

    def _previous_location(self) -> dict[str, float] | None:
        info = self._previous_station or {}
        latitude = as_coordinate(info.get("latitude"), -90, 90)
        longitude = as_coordinate(info.get("longitude"), -180, 180)
        if latitude is None or longitude is None:
            return None
        return {
            CONF_LATITUDE: latitude,
            CONF_LONGITUDE: longitude,
            "radius": DEFAULT_RADIUS_KM * 1000,
        }

    async def async_step_near_previous_location(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Open the nearby search centered on the last known station position."""
        if (location := self._previous_location()) is None:
            return await self.async_step_replace_station()
        self._search_inputs["coordinates"] = {"location": location}
        return await self.async_step_coordinates()

    async def async_step_replace_station(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Choose how to find a replacement station."""
        if self._find_station() is None:
            return self.async_create_entry(data={})
        return self.async_show_menu(step_id="replace_station", menu_options=DISCOVERY_STEPS)

    def _configured_station_ids(self) -> set[str]:
        """Return station IDs already configured on other subentries."""
        found = self._find_station()
        if found is None:
            return set()
        entry, _ = found
        return {
            station_id
            for other in entry.subentries.values()
            if other.subentry_type == SUBENTRY_TYPE_STATION
            and (station_id := str(other.data.get(CONF_STATION_ID, "")))
        }

    async def _async_create_selected_stations(
        self, station_ids: list[str], station_info: dict[str, dict[str, Any]]
    ) -> RepairsFlowResult:
        """Save one replacement on the original subentry."""
        found = self._find_station()
        if found is None:
            return self.async_create_entry(data={})
        entry, subentry = found
        (station_id,) = station_ids
        if station_id in self._configured_station_ids():
            return self.async_abort(reason="already_configured")
        name = station_info[station_id]["name"]
        self.hass.config_entries.async_update_subentry(
            entry,
            subentry,
            unique_id=station_id,
            title=subentry.data.get(CONF_CUSTOM_NAME) or name,
            data=_replacement_settings(subentry, station_id, name),
        )
        _cache_selection(self.hass, station_id, station_info[station_id])
        issue_registry.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        return self.async_create_entry(data={})

    async def async_step_remove_station(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Confirm removal of the station."""
        found = self._find_station()
        if found is not None:
            entry, subentry = found
            if user_input is None:
                return self.async_show_form(
                    step_id="remove_station",
                    description_placeholders={
                        "station": subentry.title,
                        "station_id": str(subentry.data.get(CONF_STATION_ID, "")),
                    },
                )
            self.hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
            await Store(self.hass, 1, f"{DOMAIN}.{subentry.subentry_id}.data").async_remove()
        issue_registry.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        return self.async_create_entry(data={})
