"""CSV data manager for Osservaprezzi Carburanti station information."""

from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import logging
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from errno import EXDEV
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import STORAGE_DIR
from homeassistant.util import dt as dt_util

from .const import CSV_UPDATE_INTERVAL, CSV_URL, DEFAULT_HEADERS, DOMAIN
from .csv_cache import (
    _LEGACY_CACHE_VERSION as _LEGACY_CACHE_VERSION,
)
from .csv_cache import (
    CACHE_VERSION as CACHE_VERSION,
)
from .csv_cache import (
    _decode_station_rows as _decode_station_rows,
)
from .csv_cache import (
    _decode_v2_stations as _decode_v2_stations,
)
from .csv_cache import (
    _load_json_file_sync as _load_json_file_sync,
)
from .csv_cache import (
    _write_json_file_atomic_sync as _write_json_file_atomic_sync,
)
from .csv_cache import (
    encode_cache,
    extract_cache_metadata,
)
from .data_helpers import _NULL_PLACEHOLDERS
from .discovery import normalize_search_text
from .models import _MISSING, StationRecord
from .models import _STATION_FIELD_NAMES as _STATION_FIELD_NAMES
from .runtime import get_domain_data

if TYPE_CHECKING:
    from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

CSV_INIT_RETRY_COOLDOWN_SECONDS = 300
CSV_CONNECT_TIMEOUT_SECONDS = 15
# The 3.5 MB MIMIT export regularly needs 45-90 s on slow lines; 60 s aborted valid downloads.
CSV_DOWNLOAD_TIMEOUT_SECONDS = 120
CSV_IDLE_EVICTION_SECONDS = 300
CSV_MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
CSV_DOWNLOAD_CHUNK_BYTES = 64 * 1024
CSV_MAX_MULTILINE_BUFFER = 20
ITALY_LATITUDE_RANGE = (35.0, 47.5)
ITALY_LONGITUDE_RANGE = (6.0, 19.0)
_UTF8_MULTIBYTE_RE = re.compile(
    rb"[\xc2-\xdf][\x80-\xbf]|\xe0[\xa0-\xbf][\x80-\xbf]|[\xe1-\xef][\x80-\xbf]{2}"
)
CSV_COLUMNS = {
    "idImpianto": "id",
    "Gestore": "operator",
    "Bandiera": "brand",
    "Tipo Impianto": "station_type",
    "Nome Impianto": "name",
    "Indirizzo": "address",
    "Comune": "municipality",
    "Provincia": "province",
    "Latitudine": "latitude",
    "Longitudine": "longitude",
}
REQUIRED_CSV_COLUMNS = ("id", "latitude", "longitude")


class RegistryUnavailableError(Exception):
    """Raised when no usable station registry is available."""


@dataclass(frozen=True)
class RegistrySnapshot:
    """Read-only view of the shared station registry."""

    stations: tuple[StationRecord, ...]
    updated_at: datetime | None
    is_stale: bool


@dataclass(frozen=True, slots=True)
class _ColumnIndices:
    """Pre-resolved column offsets for fast CSV row parsing."""

    id: int
    operator: int
    brand: int
    station_type: int
    name: int
    address: int
    municipality: int
    province: int
    latitude: int
    longitude: int

    @classmethod
    def from_mapping(cls, col_indices: dict[str, int]) -> _ColumnIndices:
        return cls(
            id=col_indices.get("id", -1),
            operator=col_indices.get("operator", -1),
            brand=col_indices.get("brand", -1),
            station_type=col_indices.get("station_type", -1),
            name=col_indices.get("name", -1),
            address=col_indices.get("address", -1),
            municipality=col_indices.get("municipality", -1),
            province=col_indices.get("province", -1),
            latitude=col_indices.get("latitude", -1),
            longitude=col_indices.get("longitude", -1),
        )


def _clean_unquoted_text(raw: str) -> str | None:
    """Clean a single quote-free CSV text cell."""
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "  " in cleaned or "\t" in cleaned:
        return " ".join(cleaned.split())
    if len(cleaned) <= 4 and cleaned.casefold() in _NULL_PLACEHOLDERS:
        return None
    return cleaned


def _parse_italy_coords(raw_lat: str, raw_lon: str) -> tuple[float, float] | None:
    """Parse quote-free latitude and longitude strings within Italy's bounding box."""
    try:
        latitude = float(raw_lat)
    except ValueError:
        if "," not in raw_lat:
            return None
        try:
            latitude = float(raw_lat.replace(",", "."))
        except ValueError:
            return None
    if not (ITALY_LATITUDE_RANGE[0] <= latitude <= ITALY_LATITUDE_RANGE[1]):
        return None
    try:
        longitude = float(raw_lon)
    except ValueError:
        if "," not in raw_lon:
            return None
        try:
            longitude = float(raw_lon.replace(",", "."))
        except ValueError:
            return None
    if not (ITALY_LONGITUDE_RANGE[0] <= longitude <= ITALY_LONGITUDE_RANGE[1]):
        return None
    return latitude, longitude


def _clean_cached_cell(
    raw: str,
    intern_pool: dict[str, str],
    *,
    is_brand: bool = False,
) -> str | None:
    """Clean and intern a quote-free CSV text cell for low-cardinality caches."""
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "  " in cleaned or "\t" in cleaned:
        cleaned = " ".join(cleaned.split())
    if len(cleaned) <= 4 and cleaned.casefold() in _NULL_PLACEHOLDERS:
        return None
    if is_brand and len(cleaned) == 12 and cleaned.casefold() == "pompebianche":
        cleaned = "Pompe Bianche"
    return intern_pool.setdefault(cleaned, cleaned)


def _read_station_text(
    values: list[str],
    num_values: int,
    idx: int,
    *,
    unquote_cells: bool,
    intern_pool: dict[str, str] | None = None,
    is_brand: bool = False,
) -> Any:
    """Extract and normalize one optional CSV text cell."""
    if idx < 0 or idx >= num_values:
        return _MISSING
    raw = values[idx]
    if unquote_cells and '"' in raw:
        raw = _clean_unquoted_cell(raw)
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "  " in cleaned or "\t" in cleaned:
        cleaned = " ".join(cleaned.split())
    if len(cleaned) <= 4 and cleaned.casefold() in _NULL_PLACEHOLDERS:
        return None
    if is_brand and len(cleaned) == 12 and cleaned.casefold() == "pompebianche":
        cleaned = "Pompe Bianche"
    if intern_pool is not None:
        return intern_pool.setdefault(cleaned, cleaned)
    return cleaned


def _parse_fast_coord(
    raw: str, minimum: float, maximum: float, *, unquote_cells: bool
) -> float | None:
    """Parse a CSV coordinate string on the fast path."""
    if unquote_cells and '"' in raw:
        raw = _clean_unquoted_cell(raw)
    if "," in raw:
        raw = raw.replace(",", ".")
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if minimum <= value <= maximum else None


@dataclass(frozen=True)
class _LoadedCacheBundle:
    """Decoded registry cache loaded synchronously in an executor thread."""

    metadata: dict[str, Any]
    cache_version: str
    station_version: str | None
    stations_cache: dict[str, StationRecord]
    station_types: tuple[str, ...]
    provinces: tuple[str, ...]
    snapshot: tuple[StationRecord, ...]


_KNOWN_STATION_TYPES = frozenset({"stradale", "autostradale"})


def _recover_unquoted_extra_separators(
    parts: list[str], separator: str, cols: _ColumnIndices, expected_cols: int
) -> list[str] | None:
    """Realign a standard MIMIT row split by unquoted separators in operator or station name."""
    if (
        expected_cols != 10
        or len(parts) <= 10
        or cols.id != 0
        or cols.operator != 1
        or cols.brand != 2
        or cols.station_type != 3
        or cols.name != 4
        or cols.latitude != 8
        or cols.longitude != 9
    ):
        return None
    type_pos = next(
        (
            idx
            for idx in range(3, len(parts) - 5)
            if parts[idx].strip().casefold() in _KNOWN_STATION_TYPES
        ),
        None,
    )
    if type_pos is None or type_pos < 3:
        return None
    return [
        parts[0],
        separator.join(parts[1 : type_pos - 1]),
        parts[type_pos - 1],
        parts[type_pos],
        separator.join(parts[type_pos + 1 : -5]),
        *parts[-5:],
    ]


def _clean_unquoted_cell(raw_value: str) -> str:
    """Strip surrounding quotes or a lone unbalanced quote from a fast-split CSV cell."""
    value = raw_value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1].replace('""', '"')
    if value.startswith('"') and value.count('"') == 1:
        return value[1:].strip()
    if value.endswith('"') and value.count('"') == 1:
        return value[:-1].strip()
    return value


def _decode_mixed_utf8_cp1252(raw: bytes) -> str:
    """Decode mostly UTF-8 bytes while recovering lone cp1252 bytes without mojibake."""
    chunks: list[str] = []
    position = 0
    length = len(raw)
    while position < length:
        encoding = "utf-8-sig" if position == 0 else "utf-8"
        try:
            chunks.append(raw[position:].decode(encoding))
            break
        except UnicodeDecodeError as err:
            if err.start:
                chunks.append(raw[position : position + err.start].decode(encoding))
            chunks.append(
                raw[position + err.start : position + err.end].decode("cp1252", errors="replace")
            )
            position += err.end
    return "".join(chunks)


def _collect_station_choices(stations_cache: dict[str, StationRecord], key: str) -> tuple[str, ...]:
    """Collect sorted distinct non-empty values for a station attribute."""
    return tuple(
        sorted(
            {
                value.strip()
                for station in stations_cache.values()
                if isinstance(value := station.get(key), str) and value.strip()
            },
            key=str.casefold,
        )
    )


def _migrate_legacy_files_sync(
    old_cache: str, cache_path: str, legacy_csv_paths: tuple[str, ...]
) -> None:
    """Migrate a legacy cache and remove raw CSV files in one executor call."""
    if os.path.exists(old_cache) and not os.path.exists(cache_path):
        try:
            _move_legacy_cache_sync(old_cache, cache_path)
            _LOGGER.info("Migrated legacy JSON station cache")
        except OSError as err:
            _LOGGER.warning("Failed to migrate legacy JSON station cache: %s", err)
    _remove_legacy_csv_files_sync(legacy_csv_paths)


def _remove_legacy_csv_files_sync(legacy_csv_paths: tuple[str, ...]) -> None:
    """Best-effort remove raw CSV caches created by older releases."""
    for file_path in legacy_csv_paths:
        try:
            if not os.path.exists(file_path):
                continue
            os.remove(file_path)
            _LOGGER.info("Removed legacy raw station cache")
        except OSError as err:
            _LOGGER.warning("Failed to remove legacy raw station cache: %s", err)


def _clear_cache_files_sync(
    cache_paths: tuple[str, ...], legacy_csv_paths: tuple[str, ...]
) -> bool:
    """Remove cache JSON files and legacy CSV files in one executor call."""
    success = True
    try:
        for path in cache_paths:
            if os.path.exists(path):
                os.remove(path)
                _LOGGER.info("Removed JSON station cache file")
    except OSError as err:
        _LOGGER.error("Error clearing CSV cache: %s", err)
        success = False
    _remove_legacy_csv_files_sync(legacy_csv_paths)
    return success


def _load_metadata_sync(metadata_path: str, cache_path: str) -> dict[str, Any] | None:
    """Load cache metadata and verify the registry file exists and is non-empty."""
    metadata = _load_json_file_sync(metadata_path)
    if metadata.get("version") not in (CACHE_VERSION, _LEGACY_CACHE_VERSION):
        return None
    if not os.path.getsize(cache_path):
        return {}
    return metadata


def _load_cache_bundle_sync(cache_path: str, metadata_path: str) -> _LoadedCacheBundle | None:
    """Load, validate, decode, and index a cached station registry off the event loop."""
    cache_data: dict[str, Any] | None = None
    try:
        metadata = _load_json_file_sync(metadata_path)
    except FileNotFoundError:
        cache_data = _load_json_file_sync(cache_path)
        metadata = cache_data
    cache_version = metadata.get("version", "1.0")
    if not isinstance(cache_version, str):
        raise ValueError("Cache version must be a string")
    if cache_version not in (CACHE_VERSION, _LEGACY_CACHE_VERSION):
        _LOGGER.info(
            "Cache version %s is outdated (expected %s), forcing update",
            cache_version,
            CACHE_VERSION,
        )
        return None

    if cache_data is None:
        cache_data = _load_json_file_sync(cache_path)
    station_version = cache_data.get("version")
    if station_version == _LEGACY_CACHE_VERSION:
        stations_cache = _decode_v2_stations(cache_data)
    elif station_version == CACHE_VERSION:
        stations_cache = _decode_station_rows(cache_data)
    else:
        raise ValueError(f"Unsupported station cache version: {station_version!r}")

    return _LoadedCacheBundle(
        metadata=metadata,
        cache_version=cache_version,
        station_version=station_version,
        stations_cache=stations_cache,
        station_types=_collect_station_choices(stations_cache, "station_type"),
        provinces=_collect_station_choices(stations_cache, "province"),
        snapshot=_build_registry_snapshot(stations_cache),
    )


def _build_and_save_cache_sync(
    *,
    cache_path: str,
    metadata_path: str,
    stations_cache: dict[str, StationRecord],
    last_update: datetime | None,
    separator: str,
    csv_etag: str | None,
    csv_last_modified: str | None,
    csv_extraction_date: str | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[StationRecord, ...]]:
    """Build cache payload and persist both cache and metadata atomically off the event loop."""
    station_types = _collect_station_choices(stations_cache, "station_type")
    provinces = _collect_station_choices(stations_cache, "province")
    data = encode_cache(
        stations_cache=stations_cache,
        last_update=last_update,
        separator=separator,
        csv_etag=csv_etag,
        csv_last_modified=csv_last_modified,
        station_types=station_types,
        provinces=provinces,
        csv_extraction_date=csv_extraction_date,
    )
    _write_json_file_atomic_sync(cache_path, data)
    _write_json_file_atomic_sync(metadata_path, extract_cache_metadata(data))
    return station_types, provinces, _build_registry_snapshot(stations_cache)


def _move_legacy_cache_sync(source: str, destination: str) -> None:
    """Move a legacy cache, staging cross-filesystem copies before replacing."""
    try:
        os.replace(source, destination)
    except OSError as err:
        if err.errno != EXDEV:
            raise

        with tempfile.TemporaryDirectory(dir=os.path.dirname(destination)) as temp_dir:
            staged = os.path.join(temp_dir, "cache.json")
            # Move within the target filesystem after a complete copy.
            shutil.copy2(source, staged)
            shutil.move(staged, destination)
        os.remove(source)


def _build_province_index(
    stations: tuple[StationRecord, ...],
) -> dict[str, list[int]]:
    """Group station positions by normalized province."""
    provinces: dict[str, list[int]] = {}
    for index, station in enumerate(stations):
        province = normalize_search_text(station.get("province"))
        provinces.setdefault(province, []).append(index)
    return provinces


def _build_registry_snapshot(stations: dict[str, StationRecord]) -> tuple[StationRecord, ...]:
    """Copy one registry version into immutable station mappings."""
    return tuple(stations.values())


class CSVStationManager:
    """Manager for CSV station data."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the CSV manager."""
        self.hass = hass
        self.session = async_get_clientsession(hass)
        self._stations_cache: dict[str, StationRecord] = {}
        self._cached_station_count = 0
        self._cache_reload_count = 0
        self._pinned_stations: dict[str, StationRecord] = {}
        self._absent_station_ids: set[str] = set()
        self._station_types: tuple[str, ...] = ()
        self._provinces: tuple[str, ...] = ()
        self._snapshot_cache: tuple[StationRecord, ...] | None = None
        self._snapshot_source: dict[str, StationRecord] | None = None
        self._province_index: dict[str, list[int]] | None = None
        self._last_update: datetime | None = None
        self._csv_extraction_date: str | None = None
        self._listeners: list[Callable[[], None]] = []
        self._csv_etag: str | None = None
        self._csv_last_modified: str | None = None
        self._cache_path = hass.config.path(STORAGE_DIR, f"{DOMAIN}_cache.json")
        self._metadata_path = hass.config.path(STORAGE_DIR, f"{DOMAIN}_cache_metadata.json")
        self._legacy_csv_paths = (
            hass.config.path("osservaprezzi_stations.csv"),
            hass.config.path(STORAGE_DIR, f"{DOMAIN}_stations.csv"),
        )
        self._detected_separator = "|"
        self._operation_lock = asyncio.Lock()
        self._cache_generation = 0
        self._initialized = False
        self._last_failed_init_at: float | None = None
        self._cancel_eviction: Callable[[], None] | None = None
        self._closed = False

    def _cancel_eviction_timer(self) -> None:
        if self._cancel_eviction is not None:
            self._cancel_eviction()
            self._cancel_eviction = None

    def async_close(self) -> None:
        """Cancel idle eviction and release cached registry data on close."""
        self._closed = True
        self._cancel_eviction_timer()
        self._stations_cache = {}
        self._pinned_stations.clear()
        self._absent_station_ids.clear()
        self._snapshot_cache = None
        self._snapshot_source = None
        self._province_index = None
        self._listeners.clear()

    def _schedule_eviction(self) -> None:
        if self._closed or not self._stations_cache:
            return
        self._cancel_eviction_timer()

        async def evict(_now: datetime) -> None:
            await self.async_evict_full_registry(expected_timer=cancel)

        cancel = async_call_later(self.hass, CSV_IDLE_EVICTION_SECONDS, evict)
        self._cancel_eviction = cancel

    async def _async_migrate_legacy_files(self) -> None:
        """Migrate the legacy JSON cache and remove obsolete raw CSV files."""
        old_cache = self.hass.config.path("osservaprezzi_cache.json")
        await self.hass.async_add_executor_job(
            _migrate_legacy_files_sync, old_cache, self._cache_path, self._legacy_csv_paths
        )

    async def _async_remove_legacy_csv_files(self) -> None:
        """Best-effort remove raw CSV caches created by released versions."""
        await self.hass.async_add_executor_job(
            _remove_legacy_csv_files_sync, self._legacy_csv_paths
        )

    @property
    def last_update(self) -> datetime | None:
        """Return the timestamp of the last successful registry update."""
        return self._last_update

    @property
    def stale_at(self) -> datetime | None:
        """Return when the last successful registry check expires."""
        if (last_update := self._last_update) is None:
            return None
        return last_update + timedelta(hours=CSV_UPDATE_INTERVAL)

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Subscribe to registry timestamp updates."""
        self._listeners.append(listener)

        @callback
        def unsubscribe() -> None:
            self._listeners.remove(listener)

        return unsubscribe

    @callback
    def _async_set_last_update(self, value: datetime | None) -> None:
        """Update the registry timestamp and notify subscribers."""
        self._last_update = value
        for listener in tuple(self._listeners):
            listener()

    async def async_update_csv_data(self, force_update: bool = False) -> bool:
        """Update CSV data from the remote source."""
        async with self._operation_lock:
            result = await self._async_update_csv_data(force_update)
            self._schedule_eviction()
            return result

    async def _async_update_csv_data(
        self, force_update: bool = False, *, bypass_ttl: bool = False
    ) -> bool:
        """Update CSV data while the operation lock is held."""
        try:
            now = dt_util.now()
            if (
                not force_update
                and not bypass_ttl
                and self._last_update
                and now - self._last_update < timedelta(hours=CSV_UPDATE_INTERVAL)
            ):
                _LOGGER.debug("CSV data is recent, skipping update")
                return True
            headers = self._build_csv_request_headers(force_update)
            cache_generation = self._cache_generation
            _LOGGER.info("Downloading station data from CSV: %s", CSV_URL)

            async with self.session.get(
                CSV_URL,
                headers=headers,
                timeout=aiohttp.ClientTimeout(
                    total=CSV_DOWNLOAD_TIMEOUT_SECONDS,
                    connect=CSV_CONNECT_TIMEOUT_SECONDS,
                ),
            ) as response:
                if response.status == 304:
                    if cache_generation != self._cache_generation:
                        _LOGGER.info("Ignoring CSV 304 response after cache was cleared")
                        return False
                    metadata = {
                        "last_update": now.isoformat(),
                        "version": CACHE_VERSION,
                        "station_count": self._cached_station_count,
                        "csv_separator": self._detected_separator,
                        "csv_etag": self._csv_etag,
                        "csv_last_modified": self._csv_last_modified,
                        "station_types": list(self._station_types),
                        **({"provinces": list(self._provinces)} if self._provinces else {}),
                        **(
                            {"csv_extraction_date": self._csv_extraction_date}
                            if self._csv_extraction_date
                            else {}
                        ),
                    }
                    if not await self._async_save_metadata(metadata):
                        _LOGGER.error("Failed to persist CSV 304 refresh metadata")
                        return False
                    self._last_failed_init_at = None
                    self._async_set_last_update(now)
                    _LOGGER.debug("CSV not modified, keeping cached station data")
                    return True

                if response.status != 200:
                    _LOGGER.error("Failed to download CSV: HTTP %s", response.status)
                    return False

                content = io.BytesIO()
                downloaded = 0
                async for chunk in response.content.iter_chunked(CSV_DOWNLOAD_CHUNK_BYTES):
                    downloaded += len(chunk)
                    if downloaded > CSV_MAX_DOWNLOAD_BYTES:
                        _LOGGER.error("CSV download exceeds %d bytes", CSV_MAX_DOWNLOAD_BYTES)
                        return False
                    content.write(chunk)
                csv_etag = response.headers.get("ETag")
                csv_last_modified = response.headers.get("Last-Modified")

            (
                success,
                separator,
                stations_cache,
                extraction_date,
            ) = await self.hass.async_add_executor_job(self._parse_csv_download, content)
            del content
            if not success:
                _LOGGER.error("Failed to parse CSV data")
                return False

            if cache_generation != self._cache_generation:
                _LOGGER.info("Discarding downloaded CSV because cache was cleared")
                return False

            try:
                station_types, provinces, snapshot = await self.hass.async_add_executor_job(
                    self._build_and_save_cache,
                    stations_cache,
                    now,
                    separator,
                    csv_etag,
                    csv_last_modified,
                    extraction_date,
                )
            except (OSError, TypeError, ValueError) as err:
                _LOGGER.error("Failed to persist downloaded CSV station data: %s", err)
                return False
            self._csv_etag = csv_etag
            self._csv_last_modified = csv_last_modified
            self._csv_extraction_date = extraction_date
            self._detected_separator = separator
            self._stations_cache = stations_cache
            self._cached_station_count = len(stations_cache)
            self._absent_station_ids.clear()
            self._refresh_pinned_stations()
            self._station_types = station_types
            self._provinces = provinces
            self._snapshot_cache = snapshot
            self._snapshot_source = stations_cache
            self._province_index = None
            self._last_failed_init_at = None
            self._initialized = True
            self._async_set_last_update(now)

            _LOGGER.info("Successfully updated CSV station data")
            return True

        except (TimeoutError, aiohttp.ClientError, OSError, UnicodeDecodeError, csv.Error) as err:
            _LOGGER.error("Error updating CSV data: %s", str(err) or type(err).__name__)
            return False

    def _build_csv_request_headers(self, force_update: bool) -> dict[str, str]:
        """Build request headers for the CSV download."""
        headers = {
            **DEFAULT_HEADERS,
            "Accept": "text/csv,application/csv,text/plain,*/*",
        }
        if not force_update:
            if self._csv_etag:
                headers["If-None-Match"] = self._csv_etag
            if self._csv_last_modified:
                headers["If-Modified-Since"] = self._csv_last_modified
        return headers

    def _build_column_indices(self, header_line: str, separator: str) -> dict[str, int]:
        """Build a mapping of internal column names to CSV indexes."""
        headers = [header.strip().strip('"') for header in header_line.split(separator)]

        col_indices: dict[str, int] = {}
        for csv_col, internal_col in CSV_COLUMNS.items():
            try:
                col_indices[internal_col] = headers.index(csv_col)
            except ValueError:
                _LOGGER.warning("Column '%s' not found in CSV", csv_col)
                col_indices[internal_col] = -1
        return col_indices

    def _parse_station_values(
        self,
        values: list[str],
        col_indices: dict[str, int] | _ColumnIndices,
        *,
        intern_pool: dict[str, str] | None = None,
        unquote_cells: bool = False,
    ) -> tuple[str, StationRecord] | None:
        """Parse CSV station fields into the station cache structure."""
        if not values:
            return None

        cols = (
            col_indices
            if isinstance(col_indices, _ColumnIndices)
            else _ColumnIndices.from_mapping(col_indices)
        )
        num_values = len(values)
        if (
            cols.id < 0
            or cols.id >= num_values
            or cols.latitude < 0
            or cols.latitude >= num_values
            or cols.longitude < 0
            or cols.longitude >= num_values
        ):
            return None

        raw_id = values[cols.id]
        station_id = (
            _clean_unquoted_cell(raw_id) if unquote_cells and '"' in raw_id else raw_id.strip()
        )
        if not station_id:
            return None

        latitude = _parse_fast_coord(
            values[cols.latitude], -90.0, 90.0, unquote_cells=unquote_cells
        )
        longitude = _parse_fast_coord(
            values[cols.longitude], -180.0, 180.0, unquote_cells=unquote_cells
        )
        if (
            latitude is None
            or longitude is None
            or not (
                ITALY_LATITUDE_RANGE[0] <= latitude <= ITALY_LATITUDE_RANGE[1]
                and ITALY_LONGITUDE_RANGE[0] <= longitude <= ITALY_LONGITUDE_RANGE[1]
            )
        ):
            return None

        return station_id, StationRecord(
            id=station_id,
            operator=_read_station_text(
                values, num_values, cols.operator, unquote_cells=unquote_cells
            ),
            brand=_read_station_text(
                values,
                num_values,
                cols.brand,
                unquote_cells=unquote_cells,
                intern_pool=intern_pool,
                is_brand=True,
            ),
            station_type=_read_station_text(
                values,
                num_values,
                cols.station_type,
                unquote_cells=unquote_cells,
                intern_pool=intern_pool,
            ),
            name=_read_station_text(values, num_values, cols.name, unquote_cells=unquote_cells),
            address=_read_station_text(
                values, num_values, cols.address, unquote_cells=unquote_cells
            ),
            municipality=_read_station_text(
                values,
                num_values,
                cols.municipality,
                unquote_cells=unquote_cells,
                intern_pool=intern_pool,
            ),
            province=_read_station_text(
                values,
                num_values,
                cols.province,
                unquote_cells=unquote_cells,
                intern_pool=intern_pool,
            ),
            latitude=latitude,
            longitude=longitude,
        )

    def _parse_csv_download(
        self, content: io.BytesIO
    ) -> tuple[bool, str, dict[str, StationRecord], str | None]:
        """Decode incrementally and release the download buffer before saving the cache."""
        with content:
            content.seek(0)
            stream = io.TextIOWrapper(content, encoding="utf-8-sig", newline="")
            try:
                return self._parse_csv_content_to_cache(stream)
            except UnicodeDecodeError:
                pass
            finally:
                stream.detach()
            raw = content.getvalue()
            if _UTF8_MULTIBYTE_RE.search(raw):
                decoded = _decode_mixed_utf8_cp1252(raw)
                return self._parse_csv_content_to_cache(io.StringIO(decoded))
            content.seek(0)
            with io.TextIOWrapper(content, encoding="cp1252", newline="") as fallback:
                return self._parse_csv_content_to_cache(fallback)

    def _parse_csv_content_to_cache(
        self,
        text_stream: io.TextIOBase,
    ) -> tuple[bool, str, dict[str, StationRecord], str | None]:
        """Parse CSV text into a station cache without mutating manager state."""
        extraction_date = None
        separator = self._detected_separator
        for header_line_num in range(1, 6):
            header_line = text_stream.readline()
            if not header_line:
                break
            if header_line_num == 1 and (
                match := re.fullmatch(r"Estrazione del (\d{4}-\d{2}-\d{2})", header_line.strip())
            ):
                with contextlib.suppress(ValueError):
                    extraction_date = date.fromisoformat(match[1]).isoformat()
            if "idImpianto" not in header_line:
                continue
            separator = self._get_separator(header_line)
            if "idImpianto" in (field.strip().strip('"') for field in header_line.split(separator)):
                break
        else:
            header_line = ""
        if not header_line:
            _LOGGER.error("CSV file has no station header in the first five lines")
            return False, self._detected_separator, {}, None

        col_indices = self._build_column_indices(header_line, separator)
        missing_required = [column for column in REQUIRED_CSV_COLUMNS if col_indices[column] < 0]
        if missing_required:
            _LOGGER.error("CSV is missing required columns: %s", ", ".join(missing_required))
            return False, separator, {}, None

        expected_cols = len(header_line.rstrip("\r\n").split(separator))
        stations_cache = self._parse_csv_rows(text_stream, separator, col_indices, expected_cols)
        _LOGGER.info("Parsed %d stations from CSV", len(stations_cache))
        if not stations_cache:
            _LOGGER.error("CSV contains no valid stations")
            return False, separator, {}, None
        return True, separator, stations_cache, extraction_date

    def _parse_csv_rows(
        self,
        text_stream: io.TextIOBase,
        separator: str,
        col_indices: dict[str, int],
        expected_cols: int,
    ) -> dict[str, StationRecord]:
        """Parse station rows line-first so unescaped quotes cannot swallow later rows."""
        stations_cache: dict[str, StationRecord] = {}
        intern_pool: dict[str, str] = {}
        cols = _ColumnIndices.from_mapping(col_indices)
        pending: list[str] = []

        id_idx = cols.id
        op_idx = cols.operator
        brand_idx = cols.brand
        type_idx = cols.station_type
        name_idx = cols.name
        addr_idx = cols.address
        mun_idx = cols.municipality
        prov_idx = cols.province
        lat_idx = cols.latitude
        lon_idx = cols.longitude
        all_cols_present = (
            min(
                id_idx,
                op_idx,
                brand_idx,
                type_idx,
                name_idx,
                addr_idx,
                mun_idx,
                prov_idx,
                lat_idx,
                lon_idx,
            )
            >= 0
        )
        brand_cache: dict[str, str | None] = {}
        type_cache: dict[str, str | None] = {}
        mun_cache: dict[str, str | None] = {}
        prov_cache: dict[str, str | None] = {}
        record_cls = StationRecord
        parse_coords = _parse_italy_coords
        clean_text_cell = _clean_unquoted_text

        def flush_pending() -> None:
            if not pending:
                return
            joined = "".join(pending)
            pending.clear()
            for parsed in self._parse_quoted_buffer(joined, separator, cols, intern_pool):
                stations_cache[parsed[0]] = parsed[1]

        for raw_line in text_stream:
            stripped = raw_line.rstrip("\r\n")
            if not stripped and not pending:
                continue

            parts = stripped.split(separator)
            if (
                len(parts) == expected_cols
                and all_cols_present
                and not pending
                and '"' not in stripped
            ):
                station_id = parts[id_idx].strip()
                if not station_id:
                    continue
                coords = parse_coords(parts[lat_idx], parts[lon_idx])
                if coords is None:
                    continue

                raw_brand = parts[brand_idx]
                if raw_brand not in brand_cache:
                    brand_cache[raw_brand] = _clean_cached_cell(
                        raw_brand, intern_pool, is_brand=True
                    )
                raw_type = parts[type_idx]
                if raw_type not in type_cache:
                    type_cache[raw_type] = _clean_cached_cell(raw_type, intern_pool)
                raw_mun = parts[mun_idx]
                if raw_mun not in mun_cache:
                    mun_cache[raw_mun] = _clean_cached_cell(raw_mun, intern_pool)
                raw_prov = parts[prov_idx]
                if raw_prov not in prov_cache:
                    prov_cache[raw_prov] = _clean_cached_cell(raw_prov, intern_pool)

                stations_cache[station_id] = record_cls(
                    station_id,
                    clean_text_cell(parts[op_idx]),
                    brand_cache[raw_brand],
                    type_cache[raw_type],
                    clean_text_cell(parts[name_idx]),
                    clean_text_cell(parts[addr_idx]),
                    mun_cache[raw_mun],
                    prov_cache[raw_prov],
                    coords[0],
                    coords[1],
                )
                continue

            self._parse_non_fast_csv_line(
                raw_line=raw_line,
                stripped=stripped,
                parts=parts,
                separator=separator,
                cols=cols,
                expected_cols=expected_cols,
                intern_pool=intern_pool,
                pending=pending,
                stations_cache=stations_cache,
                flush_pending=flush_pending,
            )

        if pending:
            flush_pending()
        return stations_cache

    def _parse_non_fast_csv_line(
        self,
        *,
        raw_line: str,
        stripped: str,
        parts: list[str],
        separator: str,
        cols: _ColumnIndices,
        expected_cols: int,
        intern_pool: dict[str, str],
        pending: list[str],
        stations_cache: dict[str, StationRecord],
        flush_pending: Callable[[], None],
    ) -> None:
        """Handle quoted, multiline, partial-column, or extra-separator CSV rows."""
        if len(parts) == expected_cols:
            parsed = self._parse_station_values(
                parts, cols, intern_pool=intern_pool, unquote_cells=True
            )
            if parsed is not None:
                if pending:
                    flush_pending()
                stations_cache[parsed[0]] = parsed[1]
                return
            if not pending:
                return

        if not pending and len(parts) > expected_cols:
            quoted_results = self._parse_quoted_buffer(stripped, separator, cols, intern_pool)
            if quoted_results:
                for parsed in quoted_results:
                    stations_cache[parsed[0]] = parsed[1]
            elif (
                realigned := _recover_unquoted_extra_separators(
                    parts, separator, cols, expected_cols
                )
            ) is not None:
                recovered = self._parse_station_values(
                    realigned, cols, intern_pool=intern_pool, unquote_cells=True
                )
                if recovered is not None:
                    stations_cache[recovered[0]] = recovered[1]
            return

        pending.append(raw_line)
        combined = "".join(pending)
        if combined.count('"') % 2 == 0 or len(pending) >= CSV_MAX_MULTILINE_BUFFER:
            flush_pending()

    def _parse_quoted_buffer(
        self,
        buffer: str,
        separator: str,
        cols: _ColumnIndices,
        intern_pool: dict[str, str],
    ) -> list[tuple[str, StationRecord]]:
        """Parse buffered RFC 4180 quoted rows, skipping malformed entries."""
        results: list[tuple[str, StationRecord]] = []
        reader = csv.reader(io.StringIO(buffer), delimiter=separator)
        while True:
            try:
                values = next(reader)
            except StopIteration:
                break
            except csv.Error as err:
                _LOGGER.warning("Skipping malformed CSV row: %s", err)
                continue
            try:
                parsed = self._parse_station_values(
                    values, cols, intern_pool=intern_pool, unquote_cells=False
                )
            except (IndexError, TypeError, ValueError) as err:
                _LOGGER.warning("Error parsing CSV row: %s", err)
                continue
            if parsed is not None:
                results.append(parsed)
        return results

    @staticmethod
    def _get_separator(header_line: str) -> str:
        """Return the detected CSV separator without mutating manager state."""
        pipe_count = header_line.count("|")
        semicolon_count = header_line.count(";")

        if pipe_count > semicolon_count:
            separator = "|"
            _LOGGER.debug("Detected pipe (|) separator in CSV file")
        elif semicolon_count > pipe_count:
            separator = ";"
            _LOGGER.debug("Detected semicolon (;) separator in CSV file")
        else:
            separator = "|"
            _LOGGER.debug("Separator count equal or none detected, defaulting to pipe (|)")

        return separator

    async def async_load_metadata(self) -> bool:
        """Restore registry metadata without loading station records."""
        async with self._operation_lock:
            if self._last_update is not None:
                return True
            try:
                metadata = await self.hass.async_add_executor_job(
                    _load_metadata_sync, self._metadata_path, self._cache_path
                )
                if metadata is None:
                    return False
                if not metadata:
                    await self._async_invalidate_cache_metadata()
                    return False
                last_update = self._restore_cache_metadata(metadata, require_timestamp=True)
            except FileNotFoundError as err:
                if err.filename == self._cache_path:
                    await self._async_invalidate_cache_metadata()
                return False
            except OSError, TypeError, ValueError:
                return False
            self._async_set_last_update(last_update)
            return True

    async def async_load_cached_data(self) -> bool:
        """Load cached station data from local file."""
        async with self._operation_lock:
            result = await self._async_load_cached_data()
            self._schedule_eviction()
            return result

    async def _async_load_cached_data(self) -> bool:
        """Load cached station data while the operation lock is held."""
        try:
            _LOGGER.debug("Attempting to load cache from: %s", self._cache_path)
            bundle = await self.hass.async_add_executor_job(
                _load_cache_bundle_sync, self._cache_path, self._metadata_path
            )
            if bundle is None:
                return False
            parsed_last_update = self._restore_cache_metadata(
                bundle.metadata, len(bundle.stations_cache)
            )
            self._stations_cache = bundle.stations_cache
            self._cache_reload_count += 1
            self._absent_station_ids.difference_update(bundle.stations_cache)
            self._refresh_pinned_stations()
            self._station_types = bundle.station_types
            self._provinces = bundle.provinces
            self._snapshot_cache = bundle.snapshot
            self._snapshot_source = bundle.stations_cache
            self._province_index = None
            self._async_set_last_update(parsed_last_update)
            if _LEGACY_CACHE_VERSION in (bundle.station_version, bundle.cache_version):
                try:
                    await self.hass.async_add_executor_job(
                        self._build_and_save_cache,
                        bundle.stations_cache,
                        parsed_last_update,
                        self._detected_separator,
                        self._csv_etag,
                        self._csv_last_modified,
                        self._csv_extraction_date,
                    )
                except (OSError, TypeError, ValueError) as err:
                    _LOGGER.warning(
                        "Could not rewrite v2 station cache to version %s: %s",
                        CACHE_VERSION,
                        err,
                    )
            _LOGGER.info(
                "Loaded %d stations from cache (version %s, separator: %s)",
                len(self._stations_cache),
                bundle.cache_version,
                self._detected_separator,
            )
            return True

        except FileNotFoundError:
            _LOGGER.info("No cached data found, will download from CSV")
        except (OSError, TypeError, ValueError) as err:
            _LOGGER.error("Error loading cached data: %s", err)
        await self._async_invalidate_cache_metadata()
        return False

    async def _async_invalidate_cache_metadata(self) -> None:
        """Discard the sidecar and its timestamp when its registry cannot be loaded."""
        try:
            await self.hass.async_add_executor_job(Path(self._metadata_path).unlink, True)
        except OSError as err:
            _LOGGER.warning("Could not remove invalid registry metadata: %s", err)
        self._initialized = False
        self._cached_station_count = 0
        self._csv_etag = None
        self._csv_last_modified = None
        self._csv_extraction_date = None
        self._station_types = ()
        self._provinces = ()
        if self._last_update is not None:
            self._async_set_last_update(None)

    def _restore_cache_metadata(
        self,
        metadata: dict[str, Any],
        fallback_station_count: int = 0,
        *,
        require_timestamp: bool = False,
    ) -> datetime | None:
        """Validate registry metadata before applying it."""
        last_update = metadata.get("last_update")
        separator = metadata.get("csv_separator", "|")
        csv_etag = metadata.get("csv_etag")
        csv_last_modified = metadata.get("csv_last_modified")
        extraction_date = metadata.get("csv_extraction_date")
        if extraction_date is not None and not isinstance(extraction_date, str):
            raise ValueError("Cache csv_extraction_date must be a string or null")
        if last_update is not None and not isinstance(last_update, str):
            raise ValueError("Cache last_update must be a string or null")
        if not isinstance(separator, str):
            raise ValueError("Cache csv_separator must be a string")
        if csv_etag is not None and not isinstance(csv_etag, str):
            raise ValueError("Cache csv_etag must be a string or null")
        if csv_last_modified is not None and not isinstance(csv_last_modified, str):
            raise ValueError("Cache csv_last_modified must be a string or null")
        station_count = metadata.get("station_count", fallback_station_count)
        if type(station_count) is not int or station_count < 0:
            raise ValueError("Cache station_count must be a nonnegative integer")
        station_types = metadata.get("station_types", [])
        if not isinstance(station_types, list) or not all(
            isinstance(value, str) for value in station_types
        ):
            raise ValueError("Cache station_types must be a list of strings")
        provinces = metadata.get("provinces", [])
        if not isinstance(provinces, list) or not all(
            isinstance(value, str) for value in provinces
        ):
            raise ValueError("Cache provinces must be a list of strings")
        parsed_last_update = self._parse_cached_datetime(last_update, quiet=require_timestamp)
        if require_timestamp and parsed_last_update is None:
            raise ValueError("Cache metadata requires a timestamp")
        self._detected_separator = separator
        self._csv_etag = csv_etag
        self._csv_last_modified = csv_last_modified
        self._csv_extraction_date = extraction_date
        self._cached_station_count = station_count or fallback_station_count
        self._station_types = tuple(value for item in station_types if (value := item.strip()))
        self._provinces = tuple(value for item in provinces if (value := item.strip()))
        return parsed_last_update

    def _parse_cached_datetime(self, value: str | None, *, quiet: bool = False) -> datetime | None:
        """Parse the cached last update datetime."""
        if not value:
            return None

        try:
            parsed_dt = dt_util.parse_datetime(value)
            if parsed_dt is None:
                parsed_dt = datetime.fromisoformat(value)
        except TypeError, ValueError:
            if not quiet:
                _LOGGER.warning("Could not parse last_update from cache: %s", value)
            return None

        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=dt_util.now().tzinfo)

        return parsed_dt

    async def async_save_cached_data(self) -> bool:
        """Save station data to local cache file."""
        async with self._operation_lock:
            try:
                await self.hass.async_add_executor_job(
                    self._build_and_save_cache,
                    self._stations_cache,
                    self._last_update,
                    self._detected_separator,
                    self._csv_etag,
                    self._csv_last_modified,
                    self._csv_extraction_date,
                )
            except (OSError, TypeError, ValueError) as err:
                _LOGGER.error("Error saving cached data: %s", err)
                return False
            return True

    def _build_and_save_cache(
        self,
        stations_cache: dict[str, StationRecord],
        last_update: datetime | None,
        separator: str,
        csv_etag: str | None,
        csv_last_modified: str | None,
        csv_extraction_date: str | None = None,
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[StationRecord, ...]]:
        """Encode and persist cache files synchronously inside an executor thread."""
        return _build_and_save_cache_sync(
            cache_path=self._cache_path,
            metadata_path=self._metadata_path,
            stations_cache=stations_cache,
            last_update=last_update,
            separator=separator,
            csv_etag=csv_etag,
            csv_last_modified=csv_last_modified,
            csv_extraction_date=csv_extraction_date,
        )

    def _build_cache_data(
        self,
        *,
        stations_cache: dict[str, StationRecord],
        last_update: datetime | None,
        separator: str,
        csv_etag: str | None,
        csv_last_modified: str | None,
        csv_extraction_date: str | None = None,
    ) -> dict[str, Any]:
        """Build a complete cache document from staged values."""
        return encode_cache(
            stations_cache=stations_cache,
            last_update=last_update,
            separator=separator,
            csv_etag=csv_etag,
            csv_last_modified=csv_last_modified,
            station_types=_collect_station_choices(stations_cache, "station_type"),
            provinces=_collect_station_choices(stations_cache, "province"),
            csv_extraction_date=csv_extraction_date,
        )

    async def _async_save_metadata(self, data: dict[str, Any]) -> bool:
        """Persist cache metadata atomically."""
        try:
            metadata = extract_cache_metadata(data)
            await self.hass.async_add_executor_job(
                _write_json_file_atomic_sync, self._metadata_path, metadata
            )
            return True
        except (OSError, TypeError, ValueError) as err:
            _LOGGER.error("Error saving cache metadata: %s", err)
            return False

    async def _async_save_cache_data(self, data: dict[str, Any]) -> bool:
        """Persist a prepared cache document without mutating manager state."""
        try:
            await self.hass.async_add_executor_job(
                _write_json_file_atomic_sync, self._cache_path, data
            )
            if not await self._async_save_metadata(data):
                return False
            _LOGGER.debug(
                "Saved station data to cache (version %s, separator: %s)",
                CACHE_VERSION,
                data["csv_separator"],
            )
            return True
        except (OSError, TypeError, ValueError) as err:
            _LOGGER.error("Error saving cached data: %s", err)
            return False

    def get_station_by_id(self, station_id: str) -> StationRecord | None:
        """Get station data by ID."""
        station = self._stations_cache.get(station_id) or self._pinned_stations.get(station_id)
        if station is not None:
            self._absent_station_ids.discard(station_id)
            self._pinned_stations[station_id] = station
        elif self._stations_cache:
            self._absent_station_ids.add(station_id)
        return station

    def is_data_available(self, station_id: str | None = None) -> bool:
        """Check for registry data or a known result for the requested station."""
        return bool(self._stations_cache) or (
            bool(self._pinned_stations)
            if station_id is None
            else station_id in self._pinned_stations or station_id in self._absent_station_ids
        )

    def registry_status(self) -> dict[str, Any]:
        """Return a privacy-safe summary of the registry cache."""
        last_update = self._last_update
        stale_at = self.stale_at
        is_stale = stale_at is None or dt_util.now() >= stale_at
        return {
            "initialized": self._initialized,
            "station_count": len(self._stations_cache) or self._cached_station_count,
            "last_update": last_update.isoformat() if last_update else None,
            "is_stale": is_stale,
            "separator": self._detected_separator,
            "csv_extraction_date": self._csv_extraction_date,
            "cache_reload_count": self._cache_reload_count,
            "has_etag": self._csv_etag is not None,
            "has_last_modified": self._csv_last_modified is not None,
        }

    async def async_ensure_registry(self, *, allow_stale: bool = True) -> RegistrySnapshot:
        """Initialize the registry and return an immutable snapshot."""
        initialized = await self.async_initialize()
        async with self._operation_lock:
            if (
                self._initialized
                and not self._stations_cache
                and not await self._async_load_cached_data()
            ):
                raise RegistryUnavailableError("No station registry is available")
            self._schedule_eviction()
            if not initialized and (not allow_stale or not self._stations_cache):
                raise RegistryUnavailableError("No station registry is available")
            last_update = self._last_update
            is_stale = last_update is None or dt_util.now() - last_update >= timedelta(
                hours=CSV_UPDATE_INTERVAL
            )
            if not allow_stale and is_stale:
                raise RegistryUnavailableError("The station registry is stale")
            if self._snapshot_cache is None or self._snapshot_source is not self._stations_cache:
                stations = await self.hass.async_add_executor_job(
                    _build_registry_snapshot, self._stations_cache
                )
                self._snapshot_cache = stations
                self._snapshot_source = self._stations_cache
            return RegistrySnapshot(
                stations=self._snapshot_cache,
                updated_at=last_update,
                is_stale=is_stale,
            )

    async def async_stations_for_province(
        self, snapshot: RegistrySnapshot, province: str
    ) -> tuple[StationRecord, ...]:
        """Narrow a snapshot to province matches, preserving substring search."""
        province_filter = normalize_search_text(province).strip()
        if not province_filter:
            return snapshot.stations
        async with self._operation_lock:
            if snapshot.stations is not self._snapshot_cache:
                return snapshot.stations
            if self._province_index is None:
                self._province_index = await self.hass.async_add_executor_job(
                    _build_province_index, snapshot.stations
                )
            matched_lists = [
                positions
                for key, positions in self._province_index.items()
                if province_filter in key
            ]
            if not matched_lists:
                return ()
            if len(matched_lists) == 1:
                return tuple(snapshot.stations[index] for index in matched_lists[0])
            positions = chain.from_iterable(matched_lists)
            return tuple(snapshot.stations[index] for index in sorted(positions))

    def registry_station_types(self) -> tuple[str, ...]:
        """Return station types already available in the local registry."""
        return self._station_types

    def registry_provinces(self) -> tuple[str, ...]:
        """Return provinces already available in the local registry."""
        return self._provinces

    @staticmethod
    def _collect_choices(stations_cache: dict[str, StationRecord], key: str) -> tuple[str, ...]:
        return _collect_station_choices(stations_cache, key)

    async def async_initialize(self, *, station_id: str | None = None) -> bool:
        """Initialize the CSV manager."""
        async with self._operation_lock:
            if self._initialized:
                if station_id is not None and not self.is_data_available(station_id):
                    loaded = await self._async_load_cached_data()
                    self._schedule_eviction()
                    return loaded
                return True
            if (
                self._last_failed_init_at is not None
                and time.monotonic() - self._last_failed_init_at < CSV_INIT_RETRY_COOLDOWN_SECONDS
            ):
                _LOGGER.debug("Skipping CSV initialization during failure cooldown")
                return False
            self._initialized = await self._async_initialize()
            self._last_failed_init_at = None if self._initialized else time.monotonic()
            self._schedule_eviction()
            return self._initialized

    async def _async_initialize(self) -> bool:
        """Initialize the CSV manager while the operation lock is held."""
        _LOGGER.info("Initializing CSV station data")
        await self._async_migrate_legacy_files()

        cache_loaded = await self._async_load_cached_data()
        _LOGGER.info(
            "Cache loaded: %s, Stations in cache: %d", cache_loaded, len(self._stations_cache)
        )

        if cache_loaded:
            if self._last_update:
                age_hours = (dt_util.now() - self._last_update).total_seconds() / 3600
                _LOGGER.info("Cache age: %.1f hours, Last update: %s", age_hours, self._last_update)
                if not self._stations_cache:
                    _LOGGER.warning("Cache contains 0 stations, forcing update regardless of age")
                elif age_hours < CSV_UPDATE_INTERVAL:
                    _LOGGER.info("Using recent cached station data")
                    return True
                else:
                    _LOGGER.info("Cache is stale (%.1f hours old), forcing update", age_hours)
            else:
                _LOGGER.info("No timestamp in cache, forcing update")
        else:
            _LOGGER.info("No cached data found, will download from CSV")

        _LOGGER.info("Forcing CSV data update")
        success = await self._async_update_csv_data(
            force_update=not bool(self._stations_cache), bypass_ttl=True
        )
        if success:
            _LOGGER.info("CSV update completed successfully")
        else:
            _LOGGER.error("CSV update failed")
        return success

    async def async_periodic_update(self) -> bool:
        """Perform periodic update of CSV data."""
        return await self.async_update_csv_data()

    def _refresh_pinned_stations(self) -> None:
        """Refresh pins from the loaded registry and discard absent stations."""
        self._pinned_stations = {
            station_id: self._stations_cache[station_id]
            for station_id in self._pinned_stations
            if station_id in self._stations_cache
        }

    async def async_evict_full_registry(
        self, *, expected_timer: Callable[[], None] | None = None
    ) -> None:
        """Release the full registry while retaining pinned stations."""
        async with self._operation_lock:
            if expected_timer is not None and self._cancel_eviction is not expected_timer:
                return
            self._cancel_eviction_timer()
            if self._stations_cache:
                self._refresh_pinned_stations()
            self._stations_cache = {}
            self._snapshot_cache = None
            self._snapshot_source = None
            self._province_index = None

    async def async_clear_cache(self) -> bool:
        """Clear the CSV cache files and in-memory data."""
        async with self._operation_lock:
            self._cancel_eviction_timer()
            self._cache_generation += 1
            self._initialized = False
            self._last_failed_init_at = None
            self._stations_cache = {}
            self._cached_station_count = 0
            self._pinned_stations.clear()
            self._absent_station_ids.clear()
            self._station_types = ()
            self._provinces = ()
            self._snapshot_cache = None
            self._snapshot_source = None
            self._province_index = None
            self._csv_etag = None
            self._csv_last_modified = None
            self._csv_extraction_date = None
            self._async_set_last_update(None)

            success = await self.hass.async_add_executor_job(
                _clear_cache_files_sync,
                (self._cache_path, self._metadata_path),
                self._legacy_csv_paths,
            )
            if success:
                _LOGGER.info("CSV cache cleared successfully")
            return success


def get_shared_csv_manager(hass: HomeAssistant) -> CSVStationManager:
    """Return the integration-wide station registry manager."""
    domain_data = get_domain_data(hass)
    csv_manager = domain_data.csv_manager
    if not isinstance(csv_manager, CSVStationManager):
        csv_manager = CSVStationManager(hass)
        domain_data.csv_manager = csv_manager
    return csv_manager
