"""Small pure helpers shared by station processing and presentation."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, SupportsFloat, SupportsIndex, cast
from urllib.parse import quote

from .const import LEGACY_SERVICE_MODE_SERVED, ServiceMode

if TYPE_CHECKING:
    from collections.abc import Mapping, Set

_WEIGHT_BASED_FUEL = re.compile(
    r"\b(?:biometano|metano|l-gnc|gnc|gnl|lng|cng|idrogeno|hydrogen|h2)", re.IGNORECASE
)
_HYDROGEN_FUEL = re.compile(r"\b(?:idrogeno|hydrogen|h2)\b", re.IGNORECASE)
_HORIZONTAL_SPACES = re.compile(r"[ \t]{2,}")
_NULL_PLACEHOLDERS = frozenset({"null", "n/a"})


def clean_text(value: object, *, preserve_newlines: bool = False) -> str | None:
    """Collapse redundant whitespace in external text and normalize empty values."""
    if not isinstance(value, str):
        return None
    if preserve_newlines:
        cleaned = value.strip()
        if "  " in cleaned or "\t" in cleaned:
            cleaned = _HORIZONTAL_SPACES.sub(" ", cleaned)
    else:
        cleaned = value.strip()
        if "  " in cleaned or "\t" in cleaned or "\n" in cleaned or "\r" in cleaned:
            cleaned = " ".join(cleaned.split())
    if not cleaned:
        return None
    if len(cleaned) in (3, 4) and cleaned.casefold() in _NULL_PLACEHOLDERS:
        return None
    return cleaned


def normalize_brand(value: object) -> str | None:
    """Clean external brand labels and harmonize API/CSV naming."""
    brand = clean_text(value)
    if brand is None:
        return None
    if len(brand) == 12 and brand.casefold() == "pompebianche":
        return "Pompe Bianche"
    return brand


def market_fuel_slug(fuel_name: str) -> str:
    """Return the normalized Market Summary fuel identifier."""
    return re.sub(r"[^a-z0-9]+", "_", fuel_name.strip().lower()).strip("_")


# Order matters: diesel precedes petrol so "V-Power Diesel" or "Super Diesel" classifies as diesel.
_FUEL_FAMILY_PATTERNS = {
    "diesel": re.compile(r"\b(?:gasolio|diesel\w*|hvo\w*|b7|b10|b100|xtl|gtl|excellium)\b", re.I),
    "lpg": re.compile(r"\b(?:gpl|lpg)\b", re.I),
    "methane": re.compile(r"\b(?:metano|biometano|l-gnc|gnc|gnl|lng|cng|methane)\b", re.I),
    "petrol": re.compile(
        r"\b(?:benzina|petrol|gasoline|super|e5|e10|e85|ssp|v-power|senza\s+piombo)\b", re.I
    ),
}


def fuel_family(fuel_name: str) -> str:
    """Return the normalized fuel family or 'other'."""
    normalized = fuel_name.replace("_", " ")
    for family, pattern in _FUEL_FAMILY_PATTERNS.items():
        if pattern.search(normalized):
            return family
    return "other"


def matches_fuel_family(fuel_name: str, family: str) -> bool:
    """Match the MIMIT fuel name to the requested fuel family."""
    if family not in _FUEL_FAMILY_PATTERNS:
        raise KeyError(family)
    return fuel_family(fuel_name) == family


def fuel_unit(fuel_name: str) -> str:
    """Return the price unit for the given fuel name."""
    return "€/kg" if _WEIGHT_BASED_FUEL.search(fuel_name.replace("_", " ")) else "€/L"


def is_suspect_price(price: float, fuel_name: str = "") -> bool:
    """Return whether a fuel price falls outside plausible bounds for its unit."""
    normalized = fuel_name.replace("_", " ")
    if normalized and _HYDROGEN_FUEL.search(normalized):
        return not 3.00 <= price <= 25.00
    if normalized and _WEIGHT_BASED_FUEL.search(normalized):
        return not 0.40 <= price <= 6.00
    return not 0.30 <= price <= 4.00


def osservaprezzi_url(station_id: str) -> str:
    """Return the public MIMIT station details URL."""
    return f"https://carburanti.mise.gov.it/ospzSearch/dettaglio/{quote(station_id, safe='')}"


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
        if (cleaned := clean_text(station.get(key))) is not None:
            return cleaned
    return fallback


_FUEL_DISPLAY_NAMES = {
    fuel.lower(): fuel
    for fuel in (
        "GPL",
        "LPG",
        "GNL",
        "LNG",
        "CNG",
        "HVO",
        "HVO100",
        "E5",
        "E10",
        "B7",
        "B10",
        "GNC",
        "L-GNC",
        "SSP",
        "B100",
        "XTL",
        "GTL",
        "H2",
        "E85",
        "GP",
        "WR",
        "Hi-Q",
        "HiQ",
        "V-Power",
        "AdBlue",
        "HVOlution",
        "DieselMax",
    )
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


def station_detail_url(station_id: str) -> str:
    """Return the public MIMIT detail page for a station."""
    return osservaprezzi_url(station_id)
