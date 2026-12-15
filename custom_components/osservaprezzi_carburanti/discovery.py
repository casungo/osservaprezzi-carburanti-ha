"""Pure helpers for discovering nearby fuel stations."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import asin, cos, degrees, isfinite, pi, radians, sin, sqrt

from .data_helpers import as_coordinate

EARTH_RADIUS_KM = 6371.0088


@dataclass(frozen=True)
class StationCandidate:
    """A station that matched a nearby search."""

    station_id: str
    name: str
    brand: str | None
    address: str | None
    municipality: str | None
    province: str | None
    station_type: str | None
    distance_km: float | None = None
    latitude: float | None = None
    longitude: float | None = None


def haversine_distance_km(
    latitude: float,
    longitude: float,
    station_latitude: float,
    station_longitude: float,
) -> float:
    """Calculate the great-circle distance between two points."""
    latitude_delta = radians(station_latitude - latitude)
    longitude_delta = radians(station_longitude - longitude)
    origin_latitude = radians(latitude)
    destination_latitude = radians(station_latitude)

    haversine = (
        sin(latitude_delta / 2) ** 2
        + cos(origin_latitude) * cos(destination_latitude) * sin(longitude_delta / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * asin(sqrt(haversine))


def _station_sort_id(station_id: str) -> tuple[int, int | str]:
    """Sort numeric station IDs numerically and other IDs lexicographically."""
    if station_id.isdigit():
        return 0, int(station_id)
    return 1, station_id.casefold()


def _normalize_text(value: object) -> str:
    """Normalize text for accent-insensitive local matching."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(
        character for character in text if not unicodedata.combining(character)
    ).casefold()


def _station_matches_filters(
    station: Mapping[str, object],
    *,
    municipality: str,
    province: str,
    text_filter: str | None,
    station_type: str | None,
) -> bool:
    """Return whether a station matches already-normalized query filters."""
    if municipality and municipality not in _normalize_text(station.get("municipality")):
        return False
    if province and province not in _normalize_text(station.get("province")):
        return False
    if text_filter:
        searchable = " ".join(
            _normalize_text(station.get(field))
            for field in (
                "name",
                "brand",
                "address",
                "operator",
                "municipality",
                "province",
            )
        )
        if text_filter not in searchable:
            return False

    actual_type = _normalize_text(station.get("station_type")).strip()
    if station_type in {"stradale", "autostradale"}:
        return station_type == actual_type
    return not station_type or station_type in actual_type


def _candidate_from_station(
    station: Mapping[str, object],
    *,
    distance_km: float | None,
) -> StationCandidate | None:
    """Build a candidate from a valid registry station."""
    station_id_value = station.get("id")
    if station_id_value is None:
        return None
    station_id = str(station_id_value).strip()
    if not station_id:
        return None

    name_value = station.get("name")
    name = (str(name_value).strip() if name_value is not None else "") or station_id
    return StationCandidate(
        station_id=station_id,
        name=name,
        brand=_optional_text(station.get("brand")),
        address=_optional_text(station.get("address")),
        municipality=_optional_text(station.get("municipality")),
        province=_optional_text(station.get("province")),
        station_type=_optional_text(station.get("station_type")),
        distance_km=distance_km,
        latitude=as_coordinate(station.get("latitude"), -90, 90),
        longitude=as_coordinate(station.get("longitude"), -180, 180),
    )


def find_nearby_stations(
    stations: Iterable[Mapping[str, object]],
    *,
    latitude: float,
    longitude: float,
    radius_km: float,
    limit: int | None,
    municipality: str | None = None,
    province: str | None = None,
    text_filter: str | None = None,
    station_type: str | None = None,
) -> tuple[StationCandidate, ...]:
    """Return a deterministic list of stations inside the requested radius."""
    origin_latitude = as_coordinate(latitude, -90, 90)
    origin_longitude = as_coordinate(longitude, -180, 180)
    if (
        origin_latitude is None
        or origin_longitude is None
        or isinstance(radius_km, bool)
        or not isinstance(radius_km, (int, float))
        or (isinstance(radius_km, float) and not isfinite(radius_km))
        or radius_km <= 0
        or (
            limit is not None
            and (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0)
        )
    ):
        return ()

    municipality_filter = _normalize_text(municipality).strip()
    province_filter = _normalize_text(province).strip()
    normalized_text_filter = _normalize_text(text_filter).strip() or None
    normalized_station_type = _normalize_text(station_type).strip() or None
    # Expand slightly to avoid excluding points on the boundary due to rounding.
    angular_radius = min(radius_km, pi * EARTH_RADIUS_KM) / EARTH_RADIUS_KM
    latitude_span = degrees(angular_radius) + 1e-9
    if abs(origin_latitude) + latitude_span >= 90:
        longitude_span = 180.0
    else:
        longitude_span = degrees(asin(sin(angular_radius) / cos(radians(origin_latitude)))) + 1e-9
    candidates: list[StationCandidate] = []
    for station in stations:
        if not _station_matches_filters(
            station,
            municipality=municipality_filter,
            province=province_filter,
            text_filter=normalized_text_filter,
            station_type=normalized_station_type,
        ):
            continue
        station_latitude = as_coordinate(station.get("latitude"), -90, 90)
        station_longitude = as_coordinate(station.get("longitude"), -180, 180)
        if station_latitude is None or station_longitude is None:
            continue

        if abs(station_latitude - origin_latitude) > latitude_span:
            continue
        longitude_delta = abs((station_longitude - origin_longitude + 180) % 360 - 180)
        if longitude_delta > longitude_span:
            continue

        distance_km = haversine_distance_km(
            origin_latitude,
            origin_longitude,
            station_latitude,
            station_longitude,
        )
        if distance_km > radius_km:
            continue

        candidate = _candidate_from_station(station, distance_km=distance_km)
        if candidate is not None:
            candidates.append(candidate)

    candidates.sort(
        key=lambda station: (
            station.distance_km if station.distance_km is not None else float("inf"),
            station.name.casefold(),
            _station_sort_id(station.station_id),
        )
    )
    return tuple(candidates[:limit])


def find_stations_by_area(
    stations: Iterable[Mapping[str, object]],
    *,
    municipality: str,
    province: str | None = None,
    text_filter: str | None = None,
    station_type: str | None = None,
    limit: int | None,
) -> tuple[StationCandidate, ...]:
    """Return stations matching a municipality and optional province."""
    municipality_filter = _normalize_text(municipality).strip()
    province_filter = _normalize_text(province).strip()
    normalized_text_filter = _normalize_text(text_filter).strip()
    normalized_station_type = _normalize_text(station_type).strip()
    if (
        limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0)
    ) or not any(
        (
            municipality_filter,
            province_filter,
            normalized_text_filter,
            normalized_station_type,
        )
    ):
        return ()

    candidates: list[StationCandidate] = []
    for station in stations:
        if not _station_matches_filters(
            station,
            municipality=municipality_filter,
            province=province_filter,
            text_filter=normalized_text_filter or None,
            station_type=normalized_station_type or None,
        ):
            continue
        candidate = _candidate_from_station(station, distance_km=None)
        if candidate is not None:
            candidates.append(candidate)

    candidates.sort(
        key=lambda station: (
            station.name.casefold(),
            _station_sort_id(station.station_id),
        )
    )
    return tuple(candidates[:limit])


def _optional_text(value: object) -> str | None:
    """Normalize an optional text value."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None
