"""Small pure helpers shared by station processing and presentation."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import SupportsFloat, SupportsIndex, cast
from urllib.parse import quote

from .const import ServiceMode

_WEIGHT_BASED_FUEL = re.compile(
    r"\b(?:biometano|metano|l-gnc|gnc|gnl|lng|cng|idrogeno|hydrogen|h2)", re.IGNORECASE
)


def market_fuel_slug(fuel_name: str) -> str:
    """Return the normalized Market Summary fuel identifier."""
    return re.sub(r"[^a-z0-9]+", "_", fuel_name.strip().lower()).strip("_")


_FUEL_FAMILY_PATTERNS = {
    "petrol": re.compile(r"\b(?:benzina|petrol|gasoline|super|e5|e10)\b", re.I),
    "diesel": re.compile(r"\b(?:gasolio|diesel|hvo|hvolution|b7|b10)\b", re.I),
    "lpg": re.compile(r"\b(?:gpl|lpg)\b", re.I),
    "methane": re.compile(r"\b(?:metano|biometano|gnc|gnl|lng|cng|methane)\b", re.I),
}


def matches_fuel_family(fuel_name: str, family: str) -> bool:
    """Match the MIMIT fuel name to the requested fuel family."""
    return bool(_FUEL_FAMILY_PATTERNS[family].search(fuel_name.replace("_", " ")))


def fuel_unit(fuel_name: str) -> str:
    """Return the price unit for the given fuel name."""
    return "€/kg" if _WEIGHT_BASED_FUEL.search(fuel_name.replace("_", " ")) else "€/L"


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
        coordinate = float(cast(str | bytes | bytearray | SupportsFloat | SupportsIndex, numeric))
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


def fuel_display_name(name: str) -> str:
    """Format fuel labels while preserving common acronyms."""
    acronyms = {"GPL", "GNL", "LNG", "CNG", "HVO", "E5", "E10", "B7", "B10"}
    special_names = {"hvolution": "HVOlution"}
    return " ".join(
        special_names.get(word.lower(), word.upper() if word.upper() in acronyms else word.title())
        for word in name.replace("_", " ").split()
    )


def normalize_service_mode(mode: str) -> str:
    """Match the API and legacy Italian spelling to the options value."""
    mode = mode.lower()
    return ServiceMode.SERVED if mode == "servito" else mode


def station_detail_url(station_id: str) -> str:
    """Return the public MIMIT detail page for a station."""
    return f"https://carburanti.mise.gov.it/ospzSearch/dettaglio/{station_id}"
