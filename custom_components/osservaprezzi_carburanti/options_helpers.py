"""Resolve station options with subentry overrides and integration defaults."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from .const import (
    CONF_CRON_EXPRESSION,
    CONF_PRICE_STALE_HOURS,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
    DEFAULT_CRON_EXPRESSION,
    DEFAULT_PRICE_STALE_HOURS,
)
from .data_helpers import normalize_service_mode

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.config_entries import ConfigEntry, ConfigSubentry


class StationOptions:
    """Effective station options with raw form values and normalized filters."""

    def __init__(self, values: Mapping[str, Any]) -> None:
        self._values = values

    @property
    def cron_expression(self) -> str:
        return cast("str", self._values.get(CONF_CRON_EXPRESSION, DEFAULT_CRON_EXPRESSION))

    @property
    def stale_hours(self) -> int | str:
        return cast(
            "int | str", self._values.get(CONF_PRICE_STALE_HOURS, DEFAULT_PRICE_STALE_HOURS)
        )

    @property
    def tracked_fuels(self) -> list[str]:
        return cast("list[str]", self._values.get(CONF_TRACKED_FUELS, []))

    @property
    def tracked_service_modes(self) -> list[str]:
        return [
            normalize_service_mode(mode)
            for mode in self._values.get(CONF_TRACKED_SERVICE_MODES, [])
        ]

    def fuel_filters(self) -> tuple[set[str], set[str]]:
        return (
            {cleaned.lower() for fuel in self.tracked_fuels if (cleaned := str(fuel).strip())},
            set(self.tracked_service_modes),
        )


def effective_station_options(
    entry: ConfigEntry[Any] | None, subentry: ConfigSubentry | None = None
) -> StationOptions:
    """Apply station overrides to hub options."""
    return StationOptions({**getattr(entry, "options", {}), **getattr(subentry, "data", {})})
