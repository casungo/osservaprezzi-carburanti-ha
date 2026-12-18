"""Pure helpers for discovering nearby fuel stations."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from math import asin, cos, degrees, hypot, isfinite, pi, radians, sin, sqrt
from typing import TYPE_CHECKING

from .data_helpers import as_coordinate
from .models import StationRecord

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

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
    return 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, haversine)))


def _station_sort_id(station_id: str) -> tuple[int, int | str]:
    """Sort numeric station IDs numerically and other IDs lexicographically."""
    if station_id.isdigit():
        return 0, int(station_id)
    return 1, station_id.casefold()


def normalize_search_text(value: object) -> str:
    """Normalize text for accent-insensitive local matching."""
    if not value:
        return ""
    raw = str(value)
    if raw.isascii():
        return raw.casefold()
    text = unicodedata.normalize("NFKD", raw)
    return "".join(
        character for character in text if not unicodedata.combining(character)
    ).casefold()


def station_type_matches(value: object, station_type: str) -> bool:
    """Match a registry station type regardless of capitalization or accents."""
    if not station_type:
        return True
    wanted = normalize_search_text(station_type).strip()
    if not wanted:
        return True
    actual = normalize_search_text(value).strip()
    if wanted in {"stradale", "autostradale"}:
        return actual == wanted
    return wanted in actual


def normalized_brands(brands: Iterable[str]) -> frozenset[str]:
    """Normalize nonempty brand names for exact matching."""
    return frozenset(
        normalized for brand in brands if (normalized := normalize_search_text(brand).strip())
    )


def brand_matches(value: object, brands: Collection[str], excluded: Collection[str]) -> bool:
    """Apply the brand inclusion and exclusion lists."""
    brand = normalize_search_text(value).strip()
    return (not brands or brand in brands) and brand not in excluded


def _station_matches_filters(
    station: Mapping[str, object],
    *,
    municipality: str,
    province: str,
    text_filter: str | None,
    station_type: str | None,
    brands: Collection[str],
    exclude_brands: Collection[str],
) -> bool:
    """Return whether a station matches already-normalized query filters."""
    if municipality and municipality not in normalize_search_text(station.get("municipality")):
        return False
    if province and province not in normalize_search_text(station.get("province")):
        return False
    if text_filter:
        searchable = " ".join(
            normalize_search_text(station.get(field))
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

    if station_type and not station_type_matches(station.get("station_type"), station_type):
        return False
    return not (brands or exclude_brands) or brand_matches(
        station.get("brand"), brands, exclude_brands
    )


def _candidate_from_station(
    station: Mapping[str, object],
    *,
    distance_km: float | None,
    latitude: float | None = None,
    longitude: float | None = None,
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
        latitude=as_coordinate(station.get("latitude"), -90, 90) if latitude is None else latitude,
        longitude=(
            as_coordinate(station.get("longitude"), -180, 180) if longitude is None else longitude
        ),
    )


def _segment_distance_km(
    origin: tuple[float, float],
    destination: tuple[float, float],
    point: tuple[float, float],
) -> float:
    """Measure distance to the finite segment in a local equirectangular projection."""
    if origin == destination:
        return haversine_distance_km(*origin, *point)
    longitude_scale = cos(radians((origin[0] + destination[0]) / 2))

    def project(coordinates: tuple[float, float]) -> tuple[float, float]:
        longitude_delta = (coordinates[1] - origin[1] + 180) % 360 - 180
        return radians(longitude_delta) * longitude_scale, radians(coordinates[0] - origin[0])

    dx, dy = project(destination)
    px, py = project(point)
    length_squared = dx * dx + dy * dy
    fraction = min(1.0, max(0.0, (px * dx + py * dy) / length_squared)) if length_squared else 0
    return EARTH_RADIUS_KM * hypot(px - fraction * dx, py - fraction * dy)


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
    brands: Iterable[str] = (),
    exclude_brands: Iterable[str] = (),
    destination: tuple[float, float] | None = None,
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
        or (limit is not None and (type(limit) is not int or limit <= 0))
    ):
        return ()

    included = normalized_brands(brands)
    excluded = normalized_brands(exclude_brands)
    municipality_filter = normalize_search_text(municipality).strip()
    province_filter = normalize_search_text(province).strip()
    normalized_text_filter = normalize_search_text(text_filter).strip() or None
    normalized_station_type = normalize_search_text(station_type).strip() or None
    has_filters = bool(
        municipality_filter
        or province_filter
        or normalized_text_filter
        or normalized_station_type
        or included
        or excluded
    )
    # Expand slightly to avoid excluding points on the boundary due to rounding.
    angular_radius = min(radius_km, pi * EARTH_RADIUS_KM) / EARTH_RADIUS_KM
    latitude_span = degrees(angular_radius) + 1e-9
    if destination is None:
        min_latitude = max(-90.0, origin_latitude - latitude_span)
        max_latitude = min(90.0, origin_latitude + latitude_span)
        if abs(origin_latitude) + latitude_span >= 90:
            longitude_span = 180.0
        else:
            longitude_span = (
                degrees(asin(sin(angular_radius) / cos(radians(origin_latitude)))) + 1e-9
            )
        wraps_longitude = (
            longitude_span >= 180.0
            or origin_longitude - longitude_span < -180.0
            or origin_longitude + longitude_span > 180.0
        )
        min_longitude = origin_longitude - longitude_span
        max_longitude = origin_longitude + longitude_span
    else:
        min_latitude = max(-90.0, min(origin_latitude, destination[0]) - latitude_span)
        max_latitude = min(90.0, max(origin_latitude, destination[0]) + latitude_span)
        longitude_span = 180.0
        wraps_longitude = True
        min_longitude = -180.0
        max_longitude = 180.0

    candidates: list[StationCandidate] = []
    for station in stations:
        if type(station) is StationRecord:
            raw_latitude = station.latitude
            raw_longitude = station.longitude
        else:
            raw_latitude = station.get("latitude")
            raw_longitude = station.get("longitude")

        if type(raw_latitude) is float or type(raw_latitude) is int:
            if not min_latitude <= raw_latitude <= max_latitude:
                continue
            station_latitude = float(raw_latitude)
        else:
            continue

        if type(raw_longitude) is float or type(raw_longitude) is int:
            if not -180.0 <= raw_longitude <= 180.0:
                continue
            station_longitude = float(raw_longitude)
        else:
            continue

        if destination is None:
            if not wraps_longitude:
                if not min_longitude <= station_longitude <= max_longitude:
                    continue
            elif abs((station_longitude - origin_longitude + 180) % 360 - 180) > longitude_span:
                continue
            distance_km = haversine_distance_km(
                origin_latitude, origin_longitude, station_latitude, station_longitude
            )
        else:
            distance_km = _segment_distance_km(
                (origin_latitude, origin_longitude),
                destination,
                (station_latitude, station_longitude),
            )
        if distance_km > radius_km:
            continue

        if has_filters and not _station_matches_filters(
            station,
            municipality=municipality_filter,
            province=province_filter,
            text_filter=normalized_text_filter,
            station_type=normalized_station_type,
            brands=included,
            exclude_brands=excluded,
        ):
            continue

        candidate = _candidate_from_station(
            station,
            distance_km=distance_km,
            latitude=station_latitude,
            longitude=station_longitude,
        )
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
    brands: Iterable[str] = (),
    exclude_brands: Iterable[str] = (),
    limit: int | None,
) -> tuple[StationCandidate, ...]:
    """Return stations matching a municipality and optional province."""
    included = normalized_brands(brands)
    excluded = normalized_brands(exclude_brands)
    municipality_filter = normalize_search_text(municipality).strip()
    province_filter = normalize_search_text(province).strip()
    normalized_text_filter = normalize_search_text(text_filter).strip()
    normalized_station_type = normalize_search_text(station_type).strip()
    if (limit is not None and (type(limit) is not int or limit <= 0)) or not any(
        (
            municipality_filter,
            province_filter,
            normalized_text_filter,
            normalized_station_type,
            included,
            excluded,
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
            brands=included,
            exclude_brands=excluded,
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
