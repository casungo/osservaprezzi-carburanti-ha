"""Pure helpers for discovering nearby fuel stations."""

from __future__ import annotations

import heapq
import unicodedata
from dataclasses import dataclass
from math import asin, cos, degrees, isfinite, pi, radians, sin, sqrt
from typing import TYPE_CHECKING

from .data_helpers import as_coordinate
from .models import _MISSING, StationRecord

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

EARTH_RADIUS_KM = 6371.0088


@dataclass(frozen=True, slots=True)
class _CorridorSegment:
    """Precomputed segment geometry for fast corridor distance queries."""

    origin_lat: float
    origin_lon: float
    dest_lat: float
    dest_lon: float
    lon_delta: float
    lon_scale: float
    dx: float
    dy: float
    inv_len_sq: float

    @classmethod
    def create(
        cls, origin: tuple[float, float], destination: tuple[float, float]
    ) -> _CorridorSegment:
        lon_delta = (destination[1] - origin[1] + 180.0) % 360.0 - 180.0
        lon_scale = cos(radians((origin[0] + destination[0]) / 2.0))
        dx = radians(lon_delta) * lon_scale
        dy = radians(destination[0] - origin[0])
        len_sq = dx * dx + dy * dy
        return cls(
            origin_lat=origin[0],
            origin_lon=origin[1],
            dest_lat=destination[0],
            dest_lon=destination[1],
            lon_delta=lon_delta,
            lon_scale=lon_scale,
            dx=dx,
            dy=dy,
            inv_len_sq=1.0 / len_sq if len_sq else 0.0,
        )

    def distance_km(self, point_lat: float, point_lon: float) -> float:
        """Compute spherical distance from point to the closest point on the segment."""
        if not self.inv_len_sq:
            return haversine_distance_km(self.origin_lat, self.origin_lon, point_lat, point_lon)
        px = radians((point_lon - self.origin_lon + 180.0) % 360.0 - 180.0) * self.lon_scale
        py = radians(point_lat - self.origin_lat)
        fraction = min(1.0, max(0.0, (px * self.dx + py * self.dy) * self.inv_len_sq))
        closest_lat = self.origin_lat + fraction * (self.dest_lat - self.origin_lat)
        closest_lon = (self.origin_lon + fraction * self.lon_delta + 180.0) % 360.0 - 180.0
        return haversine_distance_km(closest_lat, closest_lon, point_lat, point_lon)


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


def _station_field(station: Mapping[str, object], key: str) -> object:
    """Fast field lookup avoiding Mapping.__getitem__/get indirection on StationRecord."""
    if type(station) is StationRecord:
        value = getattr(station, key)
        return None if value is _MISSING else value
    return station.get(key)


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
    if isinstance(station, StationRecord):
        if municipality and (
            station.municipality is _MISSING
            or municipality not in normalize_search_text(station.municipality)
        ):
            return False
        if province and (
            station.province is _MISSING or province not in normalize_search_text(station.province)
        ):
            return False
        if text_filter:
            raw_fields: tuple[object, ...] = (
                station.name,
                station.brand,
                station.address,
                station.operator,
                station.municipality,
                station.province,
            )
            if " " not in text_filter:
                if not any(
                    value is not _MISSING and text_filter in normalize_search_text(value)
                    for value in raw_fields
                ):
                    return False
            else:
                searchable = " ".join(
                    normalize_search_text(None if value is _MISSING else value)
                    for value in raw_fields
                )
                if text_filter not in searchable:
                    return False
        station_type_value = None if station.station_type is _MISSING else station.station_type
        brand_value = None if station.brand is _MISSING else station.brand
    else:
        if municipality and municipality not in normalize_search_text(station.get("municipality")):
            return False
        if province and province not in normalize_search_text(station.get("province")):
            return False
        if text_filter:
            raw_fields = (
                station.get("name"),
                station.get("brand"),
                station.get("address"),
                station.get("operator"),
                station.get("municipality"),
                station.get("province"),
            )
            if " " not in text_filter:
                if not any(text_filter in normalize_search_text(value) for value in raw_fields):
                    return False
            else:
                searchable = " ".join(normalize_search_text(value) for value in raw_fields)
                if text_filter not in searchable:
                    return False
        station_type_value = station.get("station_type")
        brand_value = station.get("brand")

    if station_type and not station_type_matches(station_type_value, station_type):
        return False
    return not (brands or exclude_brands) or brand_matches(brand_value, brands, exclude_brands)


def _candidate_from_station(
    station: Mapping[str, object],
    *,
    distance_km: float | None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> StationCandidate | None:
    """Build a candidate from a valid registry station."""
    station_id_value = _station_field(station, "id")
    if station_id_value is None:
        return None
    station_id = str(station_id_value).strip()
    if not station_id:
        return None

    name_value = _station_field(station, "name")
    name = (str(name_value).strip() if name_value is not None else "") or station_id
    return StationCandidate(
        station_id=station_id,
        name=name,
        brand=_optional_text(_station_field(station, "brand")),
        address=_optional_text(_station_field(station, "address")),
        municipality=_optional_text(_station_field(station, "municipality")),
        province=_optional_text(_station_field(station, "province")),
        station_type=_optional_text(_station_field(station, "station_type")),
        distance_km=distance_km,
        latitude=as_coordinate(_station_field(station, "latitude"), -90, 90)
        if latitude is None
        else latitude,
        longitude=(
            as_coordinate(_station_field(station, "longitude"), -180, 180)
            if longitude is None
            else longitude
        ),
    )


def _segment_distance_km(
    origin: tuple[float, float],
    destination: tuple[float, float],
    point: tuple[float, float],
) -> float:
    """Measure spherical distance to the finite segment between origin and destination."""
    return _CorridorSegment.create(origin, destination).distance_km(point[0], point[1])


def _nearby_sort_key(
    distance_km: float,
    station: Mapping[str, object],
    station_id: str,
) -> tuple[float, str, tuple[int, int | str]]:
    name_value = _station_field(station, "name")
    name = (str(name_value).strip() if name_value is not None else "") or station_id
    return (distance_km, name.casefold(), _station_sort_id(station_id))


def _area_sort_key(
    station: Mapping[str, object],
    station_id: str,
) -> tuple[str, tuple[int, int | str]]:
    name_value = _station_field(station, "name")
    name = (str(name_value).strip() if name_value is not None else "") or station_id
    return (name.casefold(), _station_sort_id(station_id))


def _compute_bounding_box(
    origin_latitude: float,
    origin_longitude: float,
    radius_km: float,
    destination: tuple[float, float] | None,
) -> tuple[float, float, float, float, float, bool]:
    """Return (min_lat, max_lat, min_lon, max_lon, lon_span, wraps_longitude)."""
    angular_radius = min(radius_km, pi * EARTH_RADIUS_KM) / EARTH_RADIUS_KM
    latitude_span = degrees(angular_radius) + 1e-9
    if destination is None:
        min_latitude = max(-90.0, origin_latitude - latitude_span)
        max_latitude = min(90.0, origin_latitude + latitude_span)
        if abs(origin_latitude) + latitude_span >= 90.0:
            longitude_span = 180.0
        else:
            longitude_span = (
                degrees(asin(min(1.0, sin(angular_radius) / cos(radians(origin_latitude))))) + 1e-9
            )
        wraps_longitude = (
            longitude_span >= 180.0
            or origin_longitude - longitude_span < -180.0
            or origin_longitude + longitude_span > 180.0
        )
        return (
            min_latitude,
            max_latitude,
            origin_longitude - longitude_span,
            origin_longitude + longitude_span,
            longitude_span,
            wraps_longitude,
        )

    min_latitude = max(-90.0, min(origin_latitude, destination[0]) - latitude_span)
    max_latitude = min(90.0, max(origin_latitude, destination[0]) + latitude_span)
    max_abs_lat = max(abs(min_latitude), abs(max_latitude))
    if max_abs_lat >= 90.0:
        longitude_span = 180.0
    else:
        longitude_span = (
            degrees(asin(min(1.0, sin(angular_radius) / cos(radians(max_abs_lat))))) + 1e-9
        )
    lon_low = min(origin_longitude, destination[1]) - longitude_span
    lon_high = max(origin_longitude, destination[1]) + longitude_span
    wraps_longitude = (
        longitude_span >= 180.0
        or abs(destination[1] - origin_longitude) >= 180.0
        or lon_low < -180.0
        or lon_high > 180.0
    )
    if wraps_longitude:
        return min_latitude, max_latitude, -180.0, 180.0, 180.0, True
    return min_latitude, max_latitude, lon_low, lon_high, longitude_span, False


def _validate_nearby_query(
    latitude: float,
    longitude: float,
    radius_km: float,
    limit: int | None,
    destination: tuple[float, float] | None,
) -> tuple[float, float, tuple[float, float] | None] | None:
    """Validate coordinate search inputs and return normalized origin and destination."""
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
        return None
    normalized_destination: tuple[float, float] | None = None
    if destination is not None:
        dest_lat = as_coordinate(destination[0], -90, 90)
        dest_lon = as_coordinate(destination[1], -180, 180)
        if dest_lat is None or dest_lon is None:
            return None
        normalized_destination = (dest_lat, dest_lon)
    return origin_latitude, origin_longitude, normalized_destination


def find_nearby_stations_with_count(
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
    exclude_station_ids: Collection[str] = (),
) -> tuple[tuple[StationCandidate, ...], int]:
    """Return top matching nearby stations and the total match count."""
    validated = _validate_nearby_query(latitude, longitude, radius_km, limit, destination)
    if validated is None:
        return (), 0
    origin_latitude, origin_longitude, normalized_destination = validated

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
    min_latitude, max_latitude, min_longitude, max_longitude, longitude_span, wraps_longitude = (
        _compute_bounding_box(origin_latitude, origin_longitude, radius_km, normalized_destination)
    )
    corridor = (
        _CorridorSegment.create((origin_latitude, origin_longitude), normalized_destination)
        if normalized_destination is not None
        else None
    )

    matches: list[
        tuple[tuple[float, str, tuple[int, int | str]], float, float, float, Mapping[str, object]]
    ] = []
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

        if not wraps_longitude:
            if not min_longitude <= station_longitude <= max_longitude:
                continue
        elif (
            corridor is None
            and abs((station_longitude - origin_longitude + 180) % 360 - 180) > longitude_span
        ):
            continue

        distance_km = (
            haversine_distance_km(
                origin_latitude, origin_longitude, station_latitude, station_longitude
            )
            if corridor is None
            else corridor.distance_km(station_latitude, station_longitude)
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

        station_id_value = _station_field(station, "id")
        if station_id_value is None:
            continue
        station_id = str(station_id_value).strip()
        if not station_id or (exclude_station_ids and station_id in exclude_station_ids):
            continue

        matches.append(
            (
                _nearby_sort_key(distance_km, station, station_id),
                distance_km,
                station_latitude,
                station_longitude,
                station,
            )
        )

    total_matches = len(matches)
    selected = (
        heapq.nsmallest(limit, matches, key=lambda item: item[0])
        if limit is not None and limit < total_matches
        else sorted(matches, key=lambda item: item[0])
    )
    candidates = tuple(
        candidate
        for _, distance_km, station_latitude, station_longitude, station in selected
        if (
            candidate := _candidate_from_station(
                station,
                distance_km=distance_km,
                latitude=station_latitude,
                longitude=station_longitude,
            )
        )
        is not None
    )
    return candidates, total_matches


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
    candidates, _ = find_nearby_stations_with_count(
        stations,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        limit=limit,
        municipality=municipality,
        province=province,
        text_filter=text_filter,
        station_type=station_type,
        brands=brands,
        exclude_brands=exclude_brands,
        destination=destination,
    )
    return candidates


def find_stations_by_area_with_count(
    stations: Iterable[Mapping[str, object]],
    *,
    municipality: str,
    province: str | None = None,
    text_filter: str | None = None,
    station_type: str | None = None,
    brands: Iterable[str] = (),
    exclude_brands: Iterable[str] = (),
    limit: int | None,
    exclude_station_ids: Collection[str] = (),
) -> tuple[tuple[StationCandidate, ...], int]:
    """Return top matching stations by area filters and the total match count."""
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
        return (), 0

    matches: list[tuple[tuple[str, tuple[int, int | str]], Mapping[str, object]]] = []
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
        station_id_value = _station_field(station, "id")
        if station_id_value is None:
            continue
        station_id = str(station_id_value).strip()
        if not station_id or (exclude_station_ids and station_id in exclude_station_ids):
            continue
        matches.append((_area_sort_key(station, station_id), station))

    total_matches = len(matches)
    selected = (
        heapq.nsmallest(limit, matches, key=lambda item: item[0])
        if limit is not None and limit < total_matches
        else sorted(matches, key=lambda item: item[0])
    )
    candidates = tuple(
        candidate
        for _, station in selected
        if (candidate := _candidate_from_station(station, distance_km=None)) is not None
    )
    return candidates, total_matches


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
    candidates, _ = find_stations_by_area_with_count(
        stations,
        municipality=municipality,
        province=province,
        text_filter=text_filter,
        station_type=station_type,
        brands=brands,
        exclude_brands=exclude_brands,
        limit=limit,
    )
    return candidates


def _optional_text(value: object) -> str | None:
    """Normalize an optional text value."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None
