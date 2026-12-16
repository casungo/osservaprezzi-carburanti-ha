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
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from errno import EXDEV
from itertools import chain
from pathlib import Path
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.storage import STORAGE_DIR
from homeassistant.util import dt as dt_util
from homeassistant.util.json import json_loads_object

from .const import CSV_UPDATE_INTERVAL, CSV_URL, DEFAULT_HEADERS, DOMAIN
from .data_helpers import parse_coordinate
from .discovery import normalize_search_text
from .models import _MISSING, _STATION_FIELD_NAMES, _STATION_FIELDS, StationRecord
from .runtime import get_domain_data

_LOGGER = logging.getLogger(__name__)

CACHE_VERSION = "3.0"
_LEGACY_CACHE_VERSION = "2.0"
CSV_INIT_RETRY_COOLDOWN_SECONDS = 300
CSV_CONNECT_TIMEOUT_SECONDS = 15
# The 3.5 MB MIMIT export regularly needs 45-90 s on slow lines; 60 s aborted valid downloads.
CSV_DOWNLOAD_TIMEOUT_SECONDS = 120
CSV_IDLE_EVICTION_SECONDS = 300
CSV_MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
CSV_DOWNLOAD_CHUNK_BYTES = 64 * 1024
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
    stations: dict[str, StationRecord] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != field_count:
            raise ValueError("Cache station row must match the field count")
        station_id = row[id_index]
        if not isinstance(station_id, str) or not station_id:
            raise ValueError("Cache station id must be a non-empty string")
        if station_id in stations:
            raise ValueError("Cache station ids must be unique")

        if station_id in missing_fields:
            indices = missing_fields[station_id]
            if not isinstance(indices, list):
                raise ValueError("Cache missing field indices must be a list")
            for index in indices:
                if type(index) is not int or not 0 <= index < field_count or row[index] is not None:
                    raise ValueError("Cache missing field must point to a null cell")
                row[index] = _MISSING

        if canonical_order:
            station = StationRecord(*row)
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
        """Cancel idle eviction when the shared registry owner is removed."""
        self._closed = True
        self._cancel_eviction_timer()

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
        old_exists = await self.hass.async_add_executor_job(os.path.exists, old_cache)
        if old_exists:
            new_exists = await self.hass.async_add_executor_job(os.path.exists, self._cache_path)
            if not new_exists:
                try:
                    await self.hass.async_add_executor_job(
                        _move_legacy_cache_sync, old_cache, self._cache_path
                    )
                    _LOGGER.info("Migrated legacy JSON station cache")
                except OSError as err:
                    _LOGGER.warning("Failed to migrate legacy JSON station cache: %s", err)

        await self._async_remove_legacy_csv_files()

    async def _async_remove_legacy_csv_files(self) -> None:
        """Best-effort remove raw CSV caches created by released versions."""
        for file_path in self._legacy_csv_paths:
            try:
                exists = await self.hass.async_add_executor_job(os.path.exists, file_path)
                if not exists:
                    continue
                await self.hass.async_add_executor_job(os.remove, file_path)
                _LOGGER.info("Removed legacy raw station cache")
            except OSError as err:
                _LOGGER.warning("Failed to remove legacy raw station cache: %s", err)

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
                        "csv_extraction_date": self._csv_extraction_date,
                        "station_types": list(self._station_types),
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

            data = self._build_cache_data(
                stations_cache=stations_cache,
                last_update=now,
                separator=separator,
                csv_etag=csv_etag,
                csv_last_modified=csv_last_modified,
                csv_extraction_date=extraction_date,
            )
            if not await self._async_save_cache_data(data):
                _LOGGER.error("Failed to persist downloaded CSV station data")
                return False
            self._csv_etag = csv_etag
            self._csv_last_modified = csv_last_modified
            self._csv_extraction_date = extraction_date
            self._detected_separator = separator
            self._stations_cache = stations_cache
            self._cached_station_count = len(stations_cache)
            self._absent_station_ids.clear()
            self._refresh_pinned_stations()
            self._station_types = tuple(data["station_types"])
            self._provinces = self._collect_choices(stations_cache, "province")
            self._snapshot_cache = None
            self._snapshot_source = None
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
        col_indices: dict[str, int],
    ) -> tuple[str, StationRecord] | None:
        """Parse CSV station fields into the station cache structure."""
        if not values:
            return None

        def field(name: str) -> Any:
            idx = col_indices[name]
            if idx < 0 or idx >= len(values):
                return _MISSING
            return values[idx].strip() or None

        station_id = field("id")
        latitude_value = field("latitude")
        longitude_value = field("longitude")
        latitude = (
            parse_coordinate(latitude_value or "", -90, 90)
            if latitude_value is not _MISSING
            else None
        )
        longitude = (
            parse_coordinate(longitude_value or "", -180, 180)
            if longitude_value is not _MISSING
            else None
        )
        if (
            station_id is not _MISSING
            and station_id
            and latitude is not None
            and longitude is not None
        ):
            return station_id, StationRecord(
                id=station_id,
                operator=field("operator"),
                brand=field("brand"),
                station_type=field("station_type"),
                name=field("name"),
                address=field("address"),
                municipality=field("municipality"),
                province=field("province"),
                latitude=latitude,
                longitude=longitude,
            )
        return None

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
            content.seek(0)
            with io.TextIOWrapper(content, encoding="cp1252", newline="") as fallback:
                return self._parse_csv_content_to_cache(fallback)

    def _parse_csv_content_to_cache(
        self,
        text_stream: io.TextIOBase,
    ) -> tuple[bool, str, dict[str, StationRecord], str | None]:
        """Parse CSV text into a station cache without mutating manager state."""
        extraction_date = None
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
        stations_cache: dict[str, StationRecord] = {}

        reader = csv.reader(text_stream, delimiter=separator)
        while True:
            try:
                values = next(reader)
            except StopIteration:
                break
            except csv.Error as err:
                # The live MIMIT feed contains unescaped quotes; skip the row, not the download.
                _LOGGER.warning("Skipping malformed CSV line %d: %s", reader.line_num, err)
                continue
            try:
                parsed_station = self._parse_station_values(values, col_indices)
                if parsed_station is None:
                    continue
                station_id, station_data = parsed_station
                stations_cache[station_id] = station_data
            except (IndexError, TypeError, ValueError) as err:
                _LOGGER.warning("Error parsing CSV line %d: %s", reader.line_num, err)

        _LOGGER.info("Parsed %d stations from CSV", len(stations_cache))
        if not stations_cache:
            _LOGGER.error("CSV contains no valid stations")
            return False, separator, {}, None
        return True, separator, stations_cache, extraction_date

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
                    _load_json_file_sync, self._metadata_path
                )
                if metadata.get("version") not in (CACHE_VERSION, _LEGACY_CACHE_VERSION):
                    return False
                if not await self.hass.async_add_executor_job(os.path.getsize, self._cache_path):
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
            cache_data: dict[str, Any] | None = None
            try:
                metadata = await self.hass.async_add_executor_job(
                    _load_json_file_sync, self._metadata_path
                )
            except FileNotFoundError:
                cache_data = await self.hass.async_add_executor_job(
                    _load_json_file_sync, self._cache_path
                )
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
                return False

            if cache_data is None:
                cache_data = await self.hass.async_add_executor_job(
                    _load_json_file_sync, self._cache_path
                )
            station_version = cache_data.get("version")
            if station_version == _LEGACY_CACHE_VERSION:
                stations_cache = _decode_v2_stations(cache_data)
            elif station_version == CACHE_VERSION:
                stations_cache = _decode_station_rows(cache_data)
            else:
                raise ValueError(f"Unsupported station cache version: {station_version!r}")
            parsed_last_update = self._restore_cache_metadata(metadata, len(stations_cache))
            self._stations_cache = stations_cache
            self._cache_reload_count += 1
            self._absent_station_ids.difference_update(stations_cache)
            self._refresh_pinned_stations()
            self._station_types = self._collect_choices(stations_cache, "station_type")
            self._provinces = self._collect_choices(stations_cache, "province")
            self._snapshot_cache = None
            self._snapshot_source = None
            self._province_index = None
            self._async_set_last_update(parsed_last_update)
            if _LEGACY_CACHE_VERSION in (station_version, cache_version):
                data = self._build_cache_data(
                    stations_cache=stations_cache,
                    last_update=parsed_last_update,
                    separator=self._detected_separator,
                    csv_etag=self._csv_etag,
                    csv_last_modified=self._csv_last_modified,
                    csv_extraction_date=self._csv_extraction_date,
                )
                if not await self._async_save_cache_data(data):
                    _LOGGER.warning(
                        "Could not rewrite v2 station cache to version %s", CACHE_VERSION
                    )
            _LOGGER.info(
                "Loaded %d stations from cache (version %s, separator: %s)",
                len(self._stations_cache),
                cache_version,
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
        parsed_last_update = self._parse_cached_datetime(last_update, quiet=require_timestamp)
        if require_timestamp and parsed_last_update is None:
            raise ValueError("Cache metadata requires a timestamp")
        self._detected_separator = separator
        self._csv_etag = csv_etag
        self._csv_last_modified = csv_last_modified
        self._csv_extraction_date = extraction_date
        self._cached_station_count = station_count or fallback_station_count
        self._station_types = tuple(value for item in station_types if (value := item.strip()))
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
            data = self._build_cache_data(
                stations_cache=self._stations_cache,
                last_update=self._last_update,
                separator=self._detected_separator,
                csv_etag=self._csv_etag,
                csv_last_modified=self._csv_last_modified,
                csv_extraction_date=self._csv_extraction_date,
            )
            return await self._async_save_cache_data(data)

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
            "station_types": list(self._collect_choices(stations_cache, "station_type")),
            "last_update": last_update.isoformat() if last_update else None,
            "version": CACHE_VERSION,
            "csv_separator": separator,
            "csv_etag": csv_etag,
            "csv_last_modified": csv_last_modified,
            **({"csv_extraction_date": csv_extraction_date} if csv_extraction_date else {}),
        }

    async def _async_save_metadata(self, data: dict[str, Any]) -> bool:
        """Persist cache metadata atomically."""
        try:
            metadata = {
                key: value
                for key, value in data.items()
                if key not in {"stations", "fields", "missing_fields"}
            }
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
            positions = chain.from_iterable(
                positions
                for key, positions in self._province_index.items()
                if province_filter in key
            )
            return tuple(snapshot.stations[index] for index in sorted(positions))

    def registry_station_types(self) -> tuple[str, ...]:
        """Return station types already available in the local registry."""
        return self._station_types

    def registry_provinces(self) -> tuple[str, ...]:
        """Return provinces already available in the local registry."""
        return self._provinces

    @staticmethod
    def _collect_choices(stations_cache: dict[str, StationRecord], key: str) -> tuple[str, ...]:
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

            success = True
            try:
                for path in (self._cache_path, self._metadata_path):
                    exists = await self.hass.async_add_executor_job(os.path.exists, path)
                    if exists:
                        await self.hass.async_add_executor_job(os.remove, path)
                        _LOGGER.info("Removed JSON station cache file")
            except OSError as err:
                _LOGGER.error("Error clearing CSV cache: %s", err)
                success = False

            await self._async_remove_legacy_csv_files()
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
