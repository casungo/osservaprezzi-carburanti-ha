"""Encode and decode registry cache documents and replace them atomically."""

from __future__ import annotations

import contextlib
import os
import tempfile
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.json import json_bytes as json_bytes
from homeassistant.util.json import json_loads_object

from .const import DOMAIN
from .models import _MISSING, _STATION_FIELD_NAMES, _STATION_FIELDS, StationRecord

if TYPE_CHECKING:
    from datetime import datetime

CACHE_VERSION = "3.0"
_LEGACY_CACHE_VERSION = "2.0"


def _load_json_file_sync(path: str) -> dict[str, Any]:
    """Read and decode a JSON document synchronously."""
    with open(path, "rb") as file_handle:
        return json_loads_object(file_handle.read())


def _decode_v2_stations(cache_data: dict[str, Any]) -> dict[str, StationRecord]:
    """Validate and decode station mappings from a v2 cache."""
    records = cache_data.get("stations")
    if not isinstance(records, dict):
        raise ValueError("Cache stations must be an object of station objects")

    stations: dict[str, StationRecord] = {}
    for station_id, record in records.items():
        if not isinstance(station_id, str) or not station_id or not isinstance(record, dict):
            raise ValueError("Cache station must have a non-empty string key and an object record")
        if record.get("id", station_id) != station_id:
            raise ValueError("Cache station id must match its key")
        stations[station_id] = StationRecord.from_mapping({**record, "id": station_id})
    return stations


def _decode_station_rows(cache_data: dict[str, Any]) -> dict[str, StationRecord]:
    """Validate and decode compact station rows."""
    fields = cache_data.get("fields")
    if not isinstance(fields, list) or not all(isinstance(field, str) for field in fields):
        raise ValueError("Cache fields must be a list of strings")
    field_indices = {field: index for index, field in enumerate(fields)}
    if len(field_indices) != len(fields) or "id" not in field_indices:
        raise ValueError("Cache fields must be unique and include id")

    rows = cache_data.get("stations")
    if not isinstance(rows, list):
        raise ValueError("Cache stations must be a list of rows")
    missing_fields = cache_data.get("missing_fields", {})
    if not isinstance(missing_fields, dict):
        raise ValueError("Cache missing_fields must be an object")

    id_index = field_indices["id"]
    field_count = len(fields)
    known_indices = tuple(field_indices.get(field) for field in _STATION_FIELD_NAMES)
    canonical_order = tuple(fields) == _STATION_FIELD_NAMES
    has_extra_fields = not field_indices.keys() <= _STATION_FIELDS
    intern_pool: dict[str, str] = {}
    intern_setdefault = intern_pool.setdefault
    stations: dict[str, StationRecord] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != field_count:
            raise ValueError("Cache station row must match the field count")
        station_id = row[id_index]
        if not isinstance(station_id, str) or not station_id:
            raise ValueError("Cache station id must be a non-empty string")
        if station_id in stations:
            raise ValueError("Cache station ids must be unique")

        if missing_fields and station_id in missing_fields:
            indices = missing_fields[station_id]
            if not isinstance(indices, list):
                raise ValueError("Cache missing field indices must be a list")
            for index in indices:
                if type(index) is not int or not 0 <= index < field_count or row[index] is not None:
                    raise ValueError("Cache missing field must point to a null cell")
                row[index] = _MISSING

        if canonical_order:
            brand = row[2]
            station_type = row[3]
            municipality = row[6]
            province = row[7]
            station = StationRecord(
                station_id,
                row[1],
                intern_setdefault(brand, brand) if type(brand) is str else brand,
                intern_setdefault(station_type, station_type)
                if type(station_type) is str
                else station_type,
                row[4],
                row[5],
                intern_setdefault(municipality, municipality)
                if type(municipality) is str
                else municipality,
                intern_setdefault(province, province) if type(province) is str else province,
                row[8],
                row[9],
            )
        elif has_extra_fields:
            station = StationRecord.from_mapping(
                {
                    field: value
                    for field, value in zip(fields, row, strict=True)
                    if value is not _MISSING
                }
            )
        else:
            station = StationRecord(
                *(row[index] if index is not None else _MISSING for index in known_indices)
            )
        stations[station_id] = station
    return stations


def _write_json_file_atomic_sync(path: str, data: dict[str, Any]) -> None:
    """Encode and atomically replace a JSON document synchronously."""
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            delete=False,
            dir=os.path.dirname(path),
            prefix=f"{DOMAIN}_cache_",
            suffix=".tmp",
        ) as file_handle:
            temp_path = file_handle.name
            file_handle.write(json_bytes(data))
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            with contextlib.suppress(OSError):
                os.remove(temp_path)


def extract_cache_metadata(data: dict[str, Any]) -> dict[str, Any]:
    """Return the lightweight metadata sidecar view of a cache document."""
    return {
        key: value
        for key, value in data.items()
        if key not in {"stations", "fields", "missing_fields"}
    }


def encode_cache(
    *,
    stations_cache: dict[str, StationRecord],
    last_update: datetime | None,
    separator: str,
    csv_etag: str | None,
    csv_last_modified: str | None,
    station_types: tuple[str, ...],
    provinces: tuple[str, ...] = (),
    csv_extraction_date: str | None = None,
) -> dict[str, Any]:
    """Build a complete cache document from staged values."""
    extra_fields = dict.fromkeys(
        field for station in stations_cache.values() for field, _ in station._extra
    )
    fields = [*_STATION_FIELD_NAMES, *extra_fields]
    rows: list[list[Any]] = []
    missing_fields: dict[str, list[int]] = {}
    for station in stations_cache.values():
        row = [getattr(station, field) for field in _STATION_FIELD_NAMES]
        row.extend(station.get(field, _MISSING) for field in extra_fields)
        for index, value in enumerate(row):
            if value is _MISSING:
                missing_fields.setdefault(station.id, []).append(index)
                row[index] = None
        rows.append(row)

    return {
        "fields": fields,
        "stations": rows,
        # Absent CSV columns and empty cells both use null in the row.
        **({"missing_fields": missing_fields} if missing_fields else {}),
        "station_count": len(stations_cache),
        "station_types": list(station_types),
        **({"provinces": list(provinces)} if provinces else {}),
        "last_update": last_update.isoformat() if last_update else None,
        "version": CACHE_VERSION,
        "csv_separator": separator,
        "csv_etag": csv_etag,
        "csv_last_modified": csv_last_modified,
        **({"csv_extraction_date": csv_extraction_date} if csv_extraction_date else {}),
    }
