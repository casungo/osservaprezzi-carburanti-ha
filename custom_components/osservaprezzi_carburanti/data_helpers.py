"""Small pure helpers shared by station processing and presentation."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, SupportsFloat, SupportsIndex, cast

from .const import LEGACY_SERVICE_MODE_SERVED, ServiceMode

if TYPE_CHECKING:
    from collections.abc import Mapping, Set

_WEIGHT_BASED_FUEL = re.compile(r"\b(?:biometano|metano|l-gnc|gnl|lng|cng)", re.IGNORECASE)


def market_fuel_slug(fuel_name: str) -> str:
    """Return the normalized Market Summary fuel identifier."""
    return re.sub(r"[^a-z0-9]+", "_", fuel_name.strip().lower()).strip("_")


def fuel_unit(fuel_name: str) -> str:
    """Return the price unit for the given fuel name."""
    return "€/kg" if _WEIGHT_BASED_FUEL.search(fuel_name.replace("_", " ")) else "€/L"


def as_coordinate(value: object, minimum: float, maximum: float) -> float | None:
    """Validate a numeric coordinate without accepting booleans or nonfinite values."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not minimum <= value <= maximum:
        return None
    return float(value)


def parse_coordinate(value: object, minimum: float, maximum: float) -> float | None:
    """Convert a CSV coordinate, then apply the shared numeric validation."""
    if isinstance(value, bool):
        return None
    try:
        # Let float validate the external value and reject unsupported types.
        numeric = value.replace(",", ".") if isinstance(value, str) else value
        coordinate = float(cast("str | bytes | bytearray | SupportsFloat | SupportsIndex", numeric))
    except TypeError, ValueError, OverflowError:
        return None
    return as_coordinate(coordinate, minimum, maximum)


def station_display_name(station: Mapping[str, object], fallback: str = "") -> str:
    """Choose a public station name with a caller-supplied fallback."""
    for key in ("nomeImpianto", "name"):
        value = station.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


_FUEL_DISPLAY_NAMES = {
    **{
        fuel.lower(): fuel
        for fuel in (
            "GPL",
            "GNL",
            "LNG",
            "CNG",
            "HVO",
            "E5",
            "E10",
            "B7",
            "B10",
            "GNC",
            "L-GNC",
            "SSP",
            "B100",
            "XTL",
            "H2",
            "E85",
            "GP",
            "Hi-Q",
            "V-Power",
            "AdBlue",
            "HVOlution",
        )
    },
}


def fuel_display_name(name: str) -> str:
    """Format fuel labels while preserving common acronyms."""
    return " ".join(
        _FUEL_DISPLAY_NAMES.get(word.lower(), word.title())
        for word in name.replace("_", " ").split()
    )


def normalize_service_mode(mode: str) -> str:
    """Match the API and legacy Italian spelling to the options value."""
    mode = mode.lower()
    return ServiceMode.SERVED if mode == LEGACY_SERVICE_MODE_SERVED else mode


def parse_fuel_key(fuel_key: str) -> tuple[str, str]:
    """Split a stored fuel key, using an empty mode for unqualified names."""
    name, separator, mode = fuel_key.rpartition("_")
    return (name, normalize_service_mode(mode)) if separator else (fuel_key, "")


def is_fuel_tracked(
    fuel_name: str, service_mode: str, tracked_fuels: Set[str], tracked_modes: Set[str]
) -> bool:
    """Match a fuel against normalized filters, where an empty filter tracks all."""
    return (not tracked_modes or normalize_service_mode(service_mode) in tracked_modes) and (
        not tracked_fuels
        or fuel_name.lower() in tracked_fuels
        or fuel_display_name(fuel_name).lower() in tracked_fuels
    )
