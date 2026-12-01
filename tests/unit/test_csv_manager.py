"""Tests for CSV manager parsing logic."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.osservaprezzi_carburanti.models import StationRecord
from custom_components.osservaprezzi_carburanti.runtime import DATA_KEY

sys.path.insert(0, ".")

from custom_components.osservaprezzi_carburanti import csv_manager as csv_module
from custom_components.osservaprezzi_carburanti.csv_manager import (
    CSVStationManager,
    RegistryUnavailableError,
    get_shared_csv_manager,
)


async def _run_in_executor(func, *args):
    return func(*args)


@pytest.fixture
def csv_manager():
    hass = MagicMock()
    hass.config.path.return_value = "/tmp/test_storage"
    hass.async_add_executor_job.side_effect = _run_in_executor
    return CSVStationManager(hass)


def _parse_csv_lines(csv_manager, lines):
    success, separator, stations_cache = csv_manager._parse_csv_content_to_cache("\n".join(lines))
    if success:
        csv_manager._detected_separator = separator
        csv_manager._stations_cache = stations_cache
    return success


class FakeCSVResponse:
    """Async response context for CSV download tests."""

    def __init__(self, status=200, text="", headers=None):
        self.status = status
        self._text = text
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    async def text(self):
        return self._text


class FakeCSVSession:
    """Session fake returning a configured CSV response or exception."""

    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response


PIPE_CSV_LINES = [
    "2025-01-15T10:00:00",
    "idImpianto|Gestore|Bandiera|Tipo Impianto|Nome Impianto|Indirizzo|Comune|Provincia|Latitudine|Longitudine",
    "12345|Operator A|Brand X|Stradale|Station Alpha|Via Roma 1|Roma|RM|41.902782|12.496366",
    "67890|Operator B|Brand Y|Autostradale|Station Beta|Via Milano 2|Milano|MI|45.4642|9.1900",
    "11111|Operator C|Brand Z|Stradale|Station NoCoords|Via Napoli 3|Napoli|NA||",
]

QUOTED_PIPE_CSV_LINES = [
    "2025-01-15T10:00:00",
    "idImpianto|Gestore|Bandiera|Tipo Impianto|Nome Impianto|Indirizzo|Comune|Provincia|Latitudine|Longitudine",
    '22222|Operator D|Brand Q|Stradale|"Station | Quoted"|"Via Roma | 2"|Roma|RM|41.902782|12.496366',
]

SEMICOLON_CSV_LINES = [
    "2025-01-15T10:00:00",
    "idImpianto;Gestore;Bandiera;Tipo Impianto;Nome Impianto;Indirizzo;Comune;Provincia;Latitudine;Longitudine",
    "12345;Operator A;Brand X;Stradale;Station Alpha;Via Roma 1;Roma;RM;41,902782;12,496366",
    "67890;Operator B;Brand Y;Autostradale;Station Beta;Via Milano 2;Milano;MI;45,4642;9,1900",
]


class TestCSVParsing:
    def test_parse_pipe_separated(self, csv_manager):
        result = _parse_csv_lines(csv_manager, PIPE_CSV_LINES)
        assert result is True
        assert len(csv_manager._stations_cache) == 2
        assert "12345" in csv_manager._stations_cache
        assert "67890" in csv_manager._stations_cache

    def test_parse_lines_to_cache_does_not_mutate_manager_state(self, csv_manager):
        csv_manager._detected_separator = ";"

        success, separator, stations_cache = csv_manager._parse_csv_content_to_cache(
            "\n".join(PIPE_CSV_LINES)
        )

        assert success is True
        assert separator == "|"
        assert "12345" in stations_cache
        assert csv_manager._detected_separator == ";"
        assert csv_manager._stations_cache == {}

    def test_parse_semicolon_separated(self, csv_manager):
        result = _parse_csv_lines(csv_manager, SEMICOLON_CSV_LINES)
        assert result is True
        assert len(csv_manager._stations_cache) == 2

    def test_parse_quoted_separator_in_fields(self, csv_manager):
        result = _parse_csv_lines(csv_manager, QUOTED_PIPE_CSV_LINES)
        assert result is True
        assert csv_manager._stations_cache["22222"]["name"] == "Station | Quoted"
        assert csv_manager._stations_cache["22222"]["address"] == "Via Roma | 2"

    def test_parse_downloaded_content_with_quoted_embedded_newline(self, csv_manager):
        content = "\n".join(
            [
                "2025-01-15T10:00:00",
                "idImpianto|Gestore|Bandiera|Tipo Impianto|Nome Impianto|Indirizzo|Comune|Provincia|Latitudine|Longitudine",
                '33333|Operator E|Brand N|Stradale|"Station\nNewline"|Via Torino 4|Torino|TO|45.0703|7.6869',
            ]
        )

        success, separator, stations_cache = csv_manager._parse_csv_content_to_cache(content)

        assert success is True
        assert separator == "|"
        assert stations_cache["33333"]["name"] == "Station\nNewline"

    def test_italian_decimal_format(self, csv_manager):
        _parse_csv_lines(csv_manager, SEMICOLON_CSV_LINES)
        station = csv_manager._stations_cache.get("12345")
        assert station is not None
        assert isinstance(station["latitude"], float)
        assert isinstance(station["longitude"], float)
        assert abs(station["latitude"] - 41.902782) < 0.001

    def test_stations_without_coords_excluded(self, csv_manager):
        _parse_csv_lines(csv_manager, PIPE_CSV_LINES)
        assert "11111" not in csv_manager._stations_cache

    def test_insufficient_lines(self, csv_manager):
        assert _parse_csv_lines(csv_manager, ["header"]) is False
        assert _parse_csv_lines(csv_manager, []) is False

    @pytest.mark.parametrize(
        "content",
        [
            "<html>\n<body>Service unavailable</body>",
            "2025-01-15T10:00:00\nidImpianto|Latitudine|Longitudine",
            "2025-01-15T10:00:00\nLatitudine|Longitudine\n41.9|12.5",
            "2025-01-15T10:00:00\nidImpianto|Longitudine\n12345|12.5",
            "2025-01-15T10:00:00\nidImpianto|Latitudine\n12345|41.9",
        ],
    )
    def test_rejects_unusable_csv(self, csv_manager, content):
        success, _, stations = csv_manager._parse_csv_content_to_cache(content)

        assert success is False
        assert stations == {}

    def test_accepts_csv_without_optional_columns(self, csv_manager):
        content = "2025-01-15T10:00:00\nidImpianto|Latitudine|Longitudine\n12345|41.9|12.5"

        success, separator, stations = csv_manager._parse_csv_content_to_cache(content)

        assert success is True
        assert separator == "|"
        assert stations == {"12345": {"id": "12345", "latitude": 41.9, "longitude": 12.5}}

    def test_station_data_fields(self, csv_manager):
        _parse_csv_lines(csv_manager, PIPE_CSV_LINES)
        station = csv_manager._stations_cache["12345"]
        assert station["operator"] == "Operator A"
        assert station["brand"] == "Brand X"
        assert station["station_type"] == "Stradale"
        assert station["name"] == "Station Alpha"
        assert station["address"] == "Via Roma 1"
        assert station["municipality"] == "Roma"
        assert station["province"] == "RM"

    def test_get_station_by_id(self, csv_manager):
        _parse_csv_lines(csv_manager, PIPE_CSV_LINES)
        station = csv_manager.get_station_by_id("12345")
        assert station is not None
        assert station["name"] == "Station Alpha"

    def test_get_station_by_id_not_found(self, csv_manager):
        _parse_csv_lines(csv_manager, PIPE_CSV_LINES)
        assert csv_manager.get_station_by_id("99999") is None

    def test_is_data_available(self, csv_manager):
        assert csv_manager.is_data_available() is False
        _parse_csv_lines(csv_manager, PIPE_CSV_LINES)
        assert csv_manager.is_data_available() is True

    def test_detect_separator_pipe(self, csv_manager):
        _parse_csv_lines(csv_manager, PIPE_CSV_LINES)
        assert csv_manager._detected_separator == "|"

    def test_detect_separator_semicolon(self, csv_manager):
        _parse_csv_lines(csv_manager, SEMICOLON_CSV_LINES)
        assert csv_manager._detected_separator == ";"

    def test_get_separator_direct_branches(self):
        assert CSVStationManager._get_separator("a|b|c") == "|"
        assert CSVStationManager._get_separator("a;b;c") == ";"
        assert CSVStationManager._get_separator("abc") == "|"

    def test_build_column_indices_marks_missing_columns(self, csv_manager):
        indices = csv_manager._build_column_indices("idImpianto|Latitudine|Longitudine", "|")

        assert indices["id"] == 0
        assert indices["latitude"] == 1
        assert indices["longitude"] == 2
        assert indices["operator"] == -1

    def test_parse_station_values_empty_and_incomplete_rows(self, csv_manager):
        indices = csv_manager._build_column_indices(PIPE_CSV_LINES[1], "|")

        parsed = csv_manager._parse_station_values(PIPE_CSV_LINES[2].split("|"), indices)

        assert parsed is not None
        assert parsed[0] == "12345"
        assert csv_manager._parse_station_values([], indices) is None
        assert csv_manager._parse_station_values(["12345"], indices) is None

    def test_builds_conditional_headers(self, csv_manager):
        csv_manager._csv_etag = '"abc123"'
        csv_manager._csv_last_modified = "Wed, 01 Jan 2025 00:00:00 GMT"

        headers = csv_manager._build_csv_request_headers(force_update=False)

        assert headers["If-None-Match"] == '"abc123"'
        assert headers["If-Modified-Since"] == "Wed, 01 Jan 2025 00:00:00 GMT"

    def test_force_update_skips_conditional_headers(self, csv_manager):
        csv_manager._csv_etag = '"abc123"'
        csv_manager._csv_last_modified = "Wed, 01 Jan 2025 00:00:00 GMT"

        headers = csv_manager._build_csv_request_headers(force_update=True)

        assert "If-None-Match" not in headers
        assert "If-Modified-Since" not in headers

    def test_loads_cache_http_metadata(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor

        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")

        cache_payload = {
            "fields": ["id"],
            "stations": [["12345"]],
            "last_update": "2025-01-15T10:00:00+00:00",
            "version": "3.0",
            "csv_separator": "|",
            "csv_etag": '"abc123"',
            "csv_last_modified": "Wed, 01 Jan 2025 00:00:00 GMT",
        }
        (tmp_path / "cache.json").write_text(json.dumps(cache_payload), encoding="utf-8")

        result = asyncio.run(csv_manager.async_load_cached_data())

        assert result is True
        assert csv_manager._csv_etag == '"abc123"'
        assert csv_manager._csv_last_modified == "Wed, 01 Jan 2025 00:00:00 GMT"

    def test_load_cache_missing_file(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "missing.json")

        assert asyncio.run(csv_manager.async_load_cached_data()) is False

    def test_load_cache_invalid_json(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        csv_manager._stations_cache = {"existing": {"id": "existing"}}
        (tmp_path / "cache.json").write_text("{invalid", encoding="utf-8")

        assert asyncio.run(csv_manager.async_load_cached_data()) is False
        assert csv_manager._stations_cache == {"existing": {"id": "existing"}}

    @pytest.mark.parametrize(
        "payload",
        [
            [],
            {"version": 3},
            {"fields": None},
            {"fields": ["id", 1]},
            {"fields": ["id", "id"]},
            {"fields": ["name"]},
            {"stations": {"1": {"id": "1"}}},
            {"stations": [{"id": "1"}]},
            {"stations": [[]]},
            {"stations": [[123]]},
            {"stations": [[""]]},
            {"stations": [["1"], ["1"]]},
            {"stations": [["1"]], "missing_fields": []},
            {"stations": [["1"]], "missing_fields": {"1": 0}},
            {"stations": [["1"]], "missing_fields": {"1": ["0"]}},
            {"stations": [["1"]], "missing_fields": {"1": [-1]}},
            {"stations": [["1"]], "missing_fields": {"1": [1]}},
            {"stations": [["1"]], "missing_fields": {"1": [0]}},
            {"last_update": 1},
            {"csv_separator": 1},
            {"csv_etag": 1},
            {"csv_last_modified": 1},
        ],
    )
    def test_load_cache_rejects_invalid_shapes_without_partial_state(self, tmp_path, payload):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor
        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        csv_manager._stations_cache = {"existing": {"id": "existing"}}
        csv_manager._detected_separator = ";"
        if isinstance(payload, dict):
            payload = {"version": "3.0", "fields": ["id"], "stations": [], **payload}
        (tmp_path / "cache.json").write_text(json.dumps(payload), encoding="utf-8")

        assert asyncio.run(csv_manager.async_load_cached_data()) is False
        assert csv_manager._stations_cache == {"existing": {"id": "existing"}}
        assert csv_manager._detected_separator == ";"

    def test_load_cache_accepts_optional_metadata_from_older_document(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor
        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        (tmp_path / "cache.json").write_text(
            json.dumps({"version": "3.0", "fields": ["name", "id"], "stations": [[None, "123"]]}),
            encoding="utf-8",
        )

        assert asyncio.run(csv_manager.async_load_cached_data()) is True
        assert csv_manager._stations_cache == {"123": {"id": "123", "name": None}}
        assert csv_manager._detected_separator == "|"

    def test_load_cache_offloads_open_and_decode_together(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor
        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        (tmp_path / "cache.json").write_text(
            json.dumps({"version": "3.0", "fields": ["id"], "stations": []}), encoding="utf-8"
        )

        assert asyncio.run(csv_manager.async_load_cached_data()) is True
        hass.async_add_executor_job.assert_any_call(
            csv_module._load_json_file_sync, str(tmp_path / "cache.json")
        )

    def test_parse_cached_datetime_variants(self, csv_manager, monkeypatch):
        fixed_now = datetime(2026, 6, 1, tzinfo=UTC)

        def parse_datetime(value):
            if value == "needs-fallback":
                return None
            return datetime.fromisoformat(value)

        monkeypatch.setattr(csv_module.dt_util, "parse_datetime", parse_datetime)
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: fixed_now)

        assert csv_manager._parse_cached_datetime(None) is None
        assert csv_manager._parse_cached_datetime("bad") is None
        assert csv_manager._parse_cached_datetime("needs-fallback") is None
        parsed = csv_manager._parse_cached_datetime("2026-06-01T08:30:00")
        assert parsed == datetime(2026, 6, 1, 8, 30, tzinfo=UTC)

    def test_outdated_cache_does_not_replace_existing_memory_state(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor

        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        csv_manager._stations_cache = {"existing": {"id": "existing"}}
        csv_manager._detected_separator = ";"

        cache_payload = {
            "stations": {"12345": {"id": "12345"}},
            "last_update": "2025-01-15T10:00:00+00:00",
            "version": "1.0",
            "csv_separator": "|",
        }
        (tmp_path / "cache.json").write_text(json.dumps(cache_payload), encoding="utf-8")

        result = asyncio.run(csv_manager.async_load_cached_data())

        assert result is False
        assert csv_manager._stations_cache == {"existing": {"id": "existing"}}
        assert csv_manager._detected_separator == ";"

    def test_save_cached_data_preserves_station_and_http_metadata(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor

        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        assert _parse_csv_lines(
            csv_manager,
            [
                PIPE_CSV_LINES[0],
                "idImpianto|Bandiera|Nome Impianto|Latitudine|Longitudine",
                "12345||Station Alpha|41.90|12.49",
                "67890|Brand Y|Station Beta|45.46|9.19",
            ],
        )
        original = {key: dict(record) for key, record in csv_manager._stations_cache.items()}
        registry_json = json.dumps(
            csv_manager._stations_cache, sort_keys=True, ensure_ascii=False, default=dict
        )
        assert original["12345"]["brand"] is None
        assert "operator" not in original["12345"]
        csv_manager._last_update = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
        csv_manager._detected_separator = ";"
        csv_manager._csv_etag = '"abc123"'
        csv_manager._csv_last_modified = "Wed, 01 Jan 2025 00:00:00 GMT"

        result = asyncio.run(csv_manager.async_save_cached_data())

        assert result is True
        saved = json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))
        assert saved["fields"] == list(csv_module._STATION_FIELD_NAMES)
        assert saved["stations"][0] == [
            "12345",
            None,
            None,
            None,
            "Station Alpha",
            None,
            None,
            None,
            41.90,
            12.49,
        ]
        assert saved["last_update"] == "2026-06-01T08:30:00+00:00"
        assert saved["version"] == "3.0"
        assert saved["csv_separator"] == ";"
        assert saved["csv_etag"] == '"abc123"'
        assert saved["csv_last_modified"] == "Wed, 01 Jan 2025 00:00:00 GMT"
        assert (
            hass.async_add_executor_job.call_args.args[0] is csv_module._write_json_file_atomic_sync
        )
        assert hass.async_add_executor_job.call_args.args[1] == csv_manager._metadata_path
        metadata = json.loads(Path(csv_manager._metadata_path).read_text(encoding="utf-8"))
        assert {"stations", "fields", "missing_fields"}.isdisjoint(metadata)

        reloaded = CSVStationManager(hass)
        reloaded._cache_path = csv_manager._cache_path
        assert asyncio.run(reloaded.async_load_cached_data())
        assert {key: dict(record) for key, record in reloaded._stations_cache.items()} == original
        assert (
            json.dumps(reloaded._stations_cache, sort_keys=True, ensure_ascii=False, default=dict)
            == registry_json
        )

    def test_save_cached_data_handles_write_error(self, tmp_path, monkeypatch):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.csv_manager._write_json_file_atomic_sync",
            MagicMock(side_effect=OSError("nope")),
        )

        assert asyncio.run(csv_manager.async_save_cached_data()) is False

    @pytest.mark.parametrize("failure", [TypeError("encode"), OSError("write")])
    def test_atomic_cache_save_preserves_destination_on_json_failure(
        self, tmp_path, monkeypatch, failure
    ):
        destination = tmp_path / "cache.json"
        destination.write_bytes(b"old cache")
        monkeypatch.setattr(csv_module, "json_bytes", MagicMock(side_effect=failure))

        with pytest.raises(type(failure)):
            csv_module._write_json_file_atomic_sync(str(destination), {"stations": {}})

        assert destination.read_bytes() == b"old cache"
        assert list(tmp_path.glob("*.tmp")) == []

    def test_atomic_cache_save_preserves_destination_on_replace_failure(
        self, tmp_path, monkeypatch
    ):
        destination = tmp_path / "cache.json"
        destination.write_bytes(b"old cache")
        monkeypatch.setattr(csv_module.os, "replace", MagicMock(side_effect=OSError("replace")))

        with pytest.raises(OSError, match="replace"):
            csv_module._write_json_file_atomic_sync(str(destination), {"stations": {}})

        assert destination.read_bytes() == b"old cache"
        assert list(tmp_path.glob("*.tmp")) == []

    def test_clear_cache_removes_files_and_resets_memory_metadata(self, tmp_path):
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor

        csv_manager = CSVStationManager(hass)
        csv_manager._stations_cache = {"12345": {"id": "12345"}}
        csv_manager._cached_station_count = 1
        csv_manager._last_update = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
        csv_manager._csv_etag = '"abc123"'
        csv_manager._csv_last_modified = "Wed, 01 Jan 2025 00:00:00 GMT"
        (tmp_path / ".storage").mkdir()
        for path in (*csv_manager._legacy_csv_paths, csv_manager._cache_path):
            Path(path).write_text("{}", encoding="utf-8")

        result = asyncio.run(csv_manager.async_clear_cache())

        assert result is True
        assert csv_manager._stations_cache == {}
        assert csv_manager._last_update is None
        assert csv_manager.registry_status()["station_count"] == 0
        assert csv_manager._csv_etag is None
        assert csv_manager._csv_last_modified is None
        assert not Path(csv_manager._cache_path).exists()
        assert all(not Path(path).exists() for path in csv_manager._legacy_csv_paths)

    def test_clear_cache_handles_remove_error(self, tmp_path):
        async def raise_remove(func, *args):
            if func is __import__("os").remove and args[0] == csv_manager._cache_path:
                raise OSError("nope")
            return func(*args)

        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = raise_remove
        (tmp_path / ".storage").mkdir()
        csv_manager = CSVStationManager(hass)
        Path(csv_manager._cache_path).write_text("{}", encoding="utf-8")
        for path in csv_manager._legacy_csv_paths:
            Path(path).write_text("csv", encoding="utf-8")

        assert asyncio.run(csv_manager.async_clear_cache()) is False
        assert all(not Path(path).exists() for path in csv_manager._legacy_csv_paths)

    def test_clear_cache_removes_legacy_csv_when_json_cache_is_absent(self, tmp_path):
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor
        (tmp_path / ".storage").mkdir()
        csv_manager = CSVStationManager(hass)
        legacy_csv = Path(csv_manager._legacy_csv_paths[0])
        legacy_csv.write_text("legacy csv", encoding="utf-8")

        assert not Path(csv_manager._cache_path).exists()
        assert asyncio.run(csv_manager.async_clear_cache()) is True
        assert not legacy_csv.exists()

    def test_migrate_legacy_files_moves_json_and_removes_all_raw_csv(self, tmp_path):
        hass = MagicMock()

        def path(*parts):
            return str(tmp_path.joinpath(*parts))

        hass.config.path.side_effect = path
        hass.async_add_executor_job.side_effect = _run_in_executor
        old_csv = tmp_path / "osservaprezzi_stations.csv"
        old_cache = tmp_path / "osservaprezzi_cache.json"
        old_csv.write_text("csv", encoding="utf-8")
        old_cache.write_text("cache", encoding="utf-8")
        storage = tmp_path / ".storage"
        storage.mkdir()
        csv_manager = CSVStationManager(hass)

        asyncio.run(csv_manager._async_migrate_legacy_files())

        assert not old_csv.exists()
        assert not old_cache.exists()
        released_raw = storage / "osservaprezzi_carburanti_stations.csv"
        released_raw.write_text("csv", encoding="utf-8")

        asyncio.run(csv_manager._async_migrate_legacy_files())

        assert not old_csv.exists()
        assert not released_raw.exists()
        assert (storage / "osservaprezzi_carburanti_cache.json").read_text(
            encoding="utf-8"
        ) == "cache"

    def test_migrate_legacy_json_does_not_replace_existing_cache(self, tmp_path):
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor
        (tmp_path / ".storage").mkdir()
        old_cache = tmp_path / "osservaprezzi_cache.json"
        new_cache = tmp_path / ".storage" / "osservaprezzi_carburanti_cache.json"
        old_cache.write_text("legacy", encoding="utf-8")
        new_cache.write_text("current", encoding="utf-8")
        legacy_csv = tmp_path / "osservaprezzi_stations.csv"
        legacy_csv.write_text("legacy csv", encoding="utf-8")
        csv_manager = CSVStationManager(hass)

        asyncio.run(csv_manager._async_migrate_legacy_files())

        assert new_cache.read_text(encoding="utf-8") == "current"
        assert old_cache.read_text(encoding="utf-8") == "legacy"
        assert not legacy_csv.exists()

    def test_legacy_raw_only_initialize_downloads_fresh(self, tmp_path, monkeypatch):
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor
        old_csv = tmp_path / "osservaprezzi_stations.csv"
        old_csv.write_text("old", encoding="utf-8")
        storage = tmp_path / ".storage"
        storage.mkdir()
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(
            FakeCSVResponse(status=200, text="\n".join(PIPE_CSV_LINES))
        )
        monkeypatch.setattr(
            csv_module.dt_util,
            "now",
            lambda: datetime(2026, 6, 1, tzinfo=UTC),
        )

        assert asyncio.run(csv_manager.async_initialize()) is True

        assert not old_csv.exists()
        assert "12345" in csv_manager._stations_cache
        assert Path(csv_manager._cache_path).exists()

    def test_migrate_legacy_files_ignores_raw_cleanup_error(self, tmp_path, monkeypatch):
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor
        old_csv = tmp_path / "osservaprezzi_stations.csv"
        old_csv.write_text("old", encoding="utf-8")
        (tmp_path / ".storage").mkdir()
        csv_manager = CSVStationManager(hass)
        monkeypatch.setattr(csv_module.os, "remove", MagicMock(side_effect=OSError("nope")))

        asyncio.run(csv_manager._async_migrate_legacy_files())

        assert old_csv.exists()

    def test_migrate_legacy_files_ignores_json_migration_error(self, tmp_path, monkeypatch):
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor
        old_cache = tmp_path / "osservaprezzi_cache.json"
        old_cache.write_text("{}", encoding="utf-8")
        (tmp_path / ".storage").mkdir()
        csv_manager = CSVStationManager(hass)
        monkeypatch.setattr(csv_module.os, "replace", MagicMock(side_effect=OSError("nope")))

        asyncio.run(csv_manager._async_migrate_legacy_files())

        assert old_cache.exists()

    def test_update_skips_download_only_before_cache_expires(self, csv_manager, monkeypatch):
        now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
        csv_manager._last_update = now - timedelta(hours=24) + timedelta(seconds=1)
        session = FakeCSVSession(FakeCSVResponse(status=503))
        csv_manager.session = session
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)

        assert asyncio.run(csv_manager.async_update_csv_data()) is True
        assert session.calls == []

        now += timedelta(seconds=1)
        assert asyncio.run(csv_manager.async_update_csv_data()) is False
        assert len(session.calls) == 1

    def test_update_handles_304(self, tmp_path, monkeypatch):
        now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(FakeCSVResponse(status=304))
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)

        assert asyncio.run(csv_manager.async_update_csv_data()) is True
        assert csv_manager._last_update == now

    def test_update_304_returns_false_when_metadata_save_fails(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(FakeCSVResponse(status=304))
        csv_manager._async_save_cache_data = AsyncMock(return_value=False)

        assert asyncio.run(csv_manager.async_update_csv_data()) is False

    def test_load_cached_data_handles_missing_file(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "missing")
        hass.async_add_executor_job.side_effect = _run_in_executor
        csv_manager = CSVStationManager(hass)

        assert asyncio.run(csv_manager.async_load_cached_data()) is False

    def test_update_304_ignores_response_after_generation_change(self, tmp_path):
        class ClearingSession(FakeCSVSession):
            def get(self, *args, **kwargs):
                csv_manager._cache_generation += 1
                return super().get(*args, **kwargs)

        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        csv_manager = CSVStationManager(hass)
        csv_manager.session = ClearingSession(FakeCSVResponse(status=304))

        assert asyncio.run(csv_manager.async_update_csv_data()) is False

    def test_update_handles_http_error(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(FakeCSVResponse(status=500))

        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False

    def test_update_handles_parse_failure(self, tmp_path):
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor
        (tmp_path / ".storage").mkdir()
        csv_manager = CSVStationManager(hass)
        existing = '{"stations": {"existing": {"id": "existing"}}}'
        Path(csv_manager._cache_path).write_text(existing, encoding="utf-8")
        csv_manager.session = FakeCSVSession(FakeCSVResponse(status=200, text="bad"))

        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False
        assert Path(csv_manager._cache_path).read_text(encoding="utf-8") == existing

    def test_invalid_download_preserves_known_good_state(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor
        csv_manager = CSVStationManager(hass)
        csv_manager._csv_path = str(tmp_path / "stations.csv")
        csv_manager._stations_cache = {"existing": {"id": "existing"}}
        csv_manager._detected_separator = ";"
        csv_manager._csv_etag = '"old"'
        csv_manager._csv_last_modified = "yesterday"
        original_content = "known-good-csv"
        (tmp_path / "stations.csv").write_text(original_content, encoding="utf-8")
        csv_manager.session = FakeCSVSession(
            FakeCSVResponse(
                status=200,
                text="<html>\n<body>Service unavailable</body>",
                headers={"ETag": '"new"', "Last-Modified": "today"},
            )
        )

        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False
        assert csv_manager._stations_cache == {"existing": {"id": "existing"}}
        assert csv_manager._detected_separator == ";"
        assert csv_manager._csv_etag == '"old"'
        assert csv_manager._csv_last_modified == "yesterday"
        assert (tmp_path / "stations.csv").read_text(encoding="utf-8") == original_content

    def test_update_discards_download_after_generation_change(self, tmp_path):
        async def parse_and_clear(func, *args):
            result = func(*args)
            csv_manager._cache_generation += 1
            return result

        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = parse_and_clear
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(
            FakeCSVResponse(status=200, text="\n".join(PIPE_CSV_LINES))
        )

        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False

    def test_update_commits_downloaded_snapshot(self, tmp_path, monkeypatch):
        now_values = iter(
            [
                datetime(2026, 6, 1, 8, 30, tzinfo=UTC),
                datetime(2026, 6, 1, 8, 31, tzinfo=UTC),
            ]
        )

        async def parse_and_refresh(func, *args):
            result = func(*args)
            csv_manager._last_update = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
            return result

        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = parse_and_refresh
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(
            FakeCSVResponse(status=200, text="\n".join(PIPE_CSV_LINES))
        )
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: next(now_values))

        assert asyncio.run(csv_manager.async_update_csv_data()) is True
        assert Path(csv_manager._cache_path).exists()

    def test_update_handles_client_error(self, tmp_path):
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(aiohttp.ClientError("boom"))

        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False

    def test_parse_csv_text_logs_bad_line_and_continues(self, csv_manager, monkeypatch):
        original = csv_manager._parse_station_values
        calls = 0

        def flaky_parse(values, indices):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ValueError("bad row")
            return original(values, indices)

        monkeypatch.setattr(csv_manager, "_parse_station_values", flaky_parse)
        content = "\n".join(PIPE_CSV_LINES[:2] + PIPE_CSV_LINES[2:4])

        success, _, stations = csv_manager._parse_csv_content_to_cache(content)

        assert success is True
        assert list(stations) == ["67890"]

    def test_update_success_writes_cache_and_metadata(self, tmp_path, monkeypatch):
        now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
        hass = MagicMock()
        hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
        hass.async_add_executor_job.side_effect = _run_in_executor
        (tmp_path / ".storage").mkdir()
        csv_manager = CSVStationManager(hass)
        csv_manager.session = FakeCSVSession(
            FakeCSVResponse(
                status=200,
                text="\n".join(PIPE_CSV_LINES),
                headers={"ETag": '"abc"', "Last-Modified": "today"},
            )
        )
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)

        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is True
        assert csv_manager._csv_etag == '"abc"'
        assert csv_manager._csv_last_modified == "today"
        assert "12345" in csv_manager._stations_cache
        assert Path(csv_manager._cache_path).exists()
        assert all(not Path(path).exists() for path in csv_manager._legacy_csv_paths)

    def test_initialize_uses_recent_cache(self, csv_manager, monkeypatch):
        now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
        csv_manager._stations_cache = {"123": {"id": "123"}}
        csv_manager._last_update = now - timedelta(hours=1)
        csv_manager._async_migrate_legacy_files = AsyncMock()
        csv_manager._async_load_cached_data = AsyncMock(return_value=True)
        csv_manager._async_update_csv_data = AsyncMock()
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)

        assert asyncio.run(csv_manager.async_initialize()) is True
        csv_manager._async_update_csv_data.assert_not_awaited()

    def test_concurrent_initialize_runs_one_transaction(self, csv_manager):
        async def _exercise():
            started = asyncio.Event()
            release = asyncio.Event()

            async def initialize_once():
                started.set()
                await release.wait()
                return True

            csv_manager._async_initialize = AsyncMock(side_effect=initialize_once)
            first = asyncio.create_task(csv_manager.async_initialize())
            await started.wait()
            second = asyncio.create_task(csv_manager.async_initialize())
            await asyncio.sleep(0)
            assert not second.done()
            release.set()
            assert await asyncio.gather(first, second) == [True, True]
            csv_manager._async_initialize.assert_awaited_once()

        asyncio.run(_exercise())

    def test_ensure_registry_returns_immutable_fresh_snapshot(self, csv_manager, monkeypatch):
        now = datetime(2026, 7, 28, 8, 0, tzinfo=UTC)
        csv_manager._stations_cache = {
            "123": StationRecord(id="123", name="Station", latitude=41.9, longitude=12.5)
        }
        csv_manager._last_update = now - timedelta(hours=1)
        csv_manager.async_initialize = AsyncMock(return_value=True)
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)

        snapshot = asyncio.run(csv_manager.async_ensure_registry())

        assert snapshot.updated_at == now - timedelta(hours=1)
        assert snapshot.is_stale is False
        assert snapshot.stations[0]["name"] == "Station"
        with pytest.raises(TypeError):
            snapshot.stations[0]["name"] = "Changed"

    def test_ensure_registry_can_use_stale_cache(self, csv_manager, monkeypatch):
        now = datetime(2026, 7, 28, 8, 0, tzinfo=UTC)
        csv_manager._stations_cache = {"123": {"id": "123", "latitude": 41.9, "longitude": 12.5}}
        csv_manager._last_update = now - timedelta(days=2)
        csv_manager.async_initialize = AsyncMock(return_value=False)
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)

        snapshot = asyncio.run(csv_manager.async_ensure_registry(allow_stale=True))

        assert snapshot.is_stale is True
        assert len(snapshot.stations) == 1

    def test_ensure_registry_rejects_unavailable_or_disallowed_stale_cache(self, csv_manager):
        csv_manager.async_initialize = AsyncMock(return_value=False)

        with pytest.raises(RegistryUnavailableError):
            asyncio.run(csv_manager.async_ensure_registry())

        csv_manager._stations_cache = {"123": {"id": "123"}}
        with pytest.raises(RegistryUnavailableError):
            asyncio.run(csv_manager.async_ensure_registry(allow_stale=False))

    def test_registry_status_reports_cache_health(self, csv_manager, monkeypatch):
        now = datetime(2026, 6, 2, tzinfo=UTC)
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)
        csv_manager._initialized = True
        csv_manager._stations_cache = {"123": {"id": "123"}}
        csv_manager._last_update = now - timedelta(hours=1)
        csv_manager._detected_separator = ";"
        csv_manager._csv_etag = '"etag"'
        csv_manager._csv_last_modified = "Mon, 01 Jun 2026 00:00:00 GMT"

        assert csv_manager.registry_status() == {
            "initialized": True,
            "station_count": 1,
            "last_update": "2026-06-01T23:00:00+00:00",
            "is_stale": False,
            "separator": ";",
            "has_etag": True,
            "has_last_modified": True,
        }

    def test_registry_status_reports_missing_cache_as_stale(self, csv_manager, monkeypatch):
        monkeypatch.setattr(
            csv_module.dt_util,
            "now",
            lambda: datetime(2026, 6, 2, tzinfo=UTC),
        )

        status = csv_manager.registry_status()

        assert status["last_update"] is None
        assert status["is_stale"] is True
        assert status["has_etag"] is False
        assert status["has_last_modified"] is False

    def test_get_shared_csv_manager_reuses_domain_owner(self):
        hass = MagicMock()
        hass.data = {}
        hass.config.path.return_value = "/tmp/test_storage"

        first = get_shared_csv_manager(hass)
        second = get_shared_csv_manager(hass)

        assert second is first
        assert hass.data[DATA_KEY].csv_manager is first

    def test_initialize_updates_stale_cache(self, csv_manager, monkeypatch):
        monkeypatch.setattr(
            csv_module.dt_util,
            "now",
            lambda: datetime(2026, 6, 3, tzinfo=UTC),
        )
        csv_manager._async_migrate_legacy_files = AsyncMock()
        csv_manager._async_load_cached_data = AsyncMock(return_value=True)
        csv_manager._last_update = datetime(2026, 6, 1, tzinfo=UTC)
        csv_manager._stations_cache = {"123": {"id": "123"}}
        csv_manager._async_update_csv_data = AsyncMock(return_value=True)

        assert asyncio.run(csv_manager.async_initialize()) is True
        csv_manager._async_update_csv_data.assert_awaited_once_with(
            force_update=not bool(csv_manager._stations_cache), bypass_ttl=True
        )

    @pytest.mark.parametrize(
        ("cache_loaded", "last_update", "stations", "update_result"),
        [
            (False, None, {}, True),
            (True, None, {"123": {"id": "123"}}, True),
            (True, datetime(2026, 6, 1, tzinfo=UTC), {}, False),
        ],
    )
    def test_initialize_forces_update_when_cache_unusable(
        self,
        csv_manager,
        monkeypatch,
        cache_loaded,
        last_update,
        stations,
        update_result,
    ):
        monkeypatch.setattr(
            csv_module.dt_util,
            "now",
            lambda: datetime(2026, 6, 2, tzinfo=UTC),
        )
        csv_manager._async_migrate_legacy_files = AsyncMock()
        csv_manager._async_load_cached_data = AsyncMock(return_value=cache_loaded)
        csv_manager._last_update = last_update
        csv_manager._stations_cache = stations
        csv_manager._async_update_csv_data = AsyncMock(return_value=update_result)

        assert asyncio.run(csv_manager.async_initialize()) is update_result
        csv_manager._async_update_csv_data.assert_awaited_once_with(
            force_update=not bool(csv_manager._stations_cache), bypass_ttl=True
        )

    def test_periodic_update_propagates_update_result(self, csv_manager):
        csv_manager.async_update_csv_data = AsyncMock(return_value=True)
        assert asyncio.run(csv_manager.async_periodic_update()) is True

        csv_manager.async_update_csv_data = AsyncMock(return_value=False)
        assert asyncio.run(csv_manager.async_periodic_update()) is False

    def test_update_persistence_failure_preserves_memory_state(self, tmp_path, monkeypatch):
        now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
        hass = MagicMock()
        hass.config.path.return_value = str(tmp_path / "unused")
        hass.async_add_executor_job.side_effect = _run_in_executor
        csv_manager = CSVStationManager(hass)
        csv_manager._cache_path = str(tmp_path / "cache.json")
        csv_manager._stations_cache = {"existing": {"id": "existing"}}
        csv_manager._last_update = datetime(2026, 5, 1, tzinfo=UTC)
        csv_manager.session = FakeCSVSession(
            FakeCSVResponse(status=200, text="\n".join(PIPE_CSV_LINES))
        )
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)
        monkeypatch.setattr(
            csv_module, "_write_json_file_atomic_sync", MagicMock(side_effect=OSError("full"))
        )

        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False
        assert csv_manager._stations_cache == {"existing": {"id": "existing"}}
        assert csv_manager._last_update == datetime(2026, 5, 1, tzinfo=UTC)

    def test_public_transactions_serialize_while_downloading(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            csv_module.dt_util,
            "now",
            lambda: datetime(2026, 6, 1, 8, 30, tzinfo=UTC),
        )

        async def _exercise():
            hass = MagicMock()
            hass.config.path.return_value = str(tmp_path / "unused")
            hass.async_add_executor_job.side_effect = _run_in_executor

            csv_manager = CSVStationManager(hass)
            csv_manager._cache_path = str(tmp_path / "cache.json")

            text_started = asyncio.Event()
            release_text = asyncio.Event()

            class FakeResponse:
                status = 200
                headers = {  # noqa: RUF012
                    "ETag": '"abc123"',
                    "Last-Modified": "Wed, 01 Jan 2025 00:00:00 GMT",
                }

                async def __aenter__(self):
                    return self

                async def __aexit__(self, exc_type, exc, traceback):
                    return None

                async def text(self):
                    text_started.set()
                    await release_text.wait()
                    return "\n".join(PIPE_CSV_LINES)

            class FakeSession:
                def get(self, *args, **kwargs):
                    return FakeResponse()

            csv_manager.session = FakeSession()

            update_task = asyncio.create_task(csv_manager.async_update_csv_data(force_update=True))
            await asyncio.wait_for(text_started.wait(), timeout=1)

            load_task = asyncio.create_task(csv_manager.async_load_cached_data())
            await asyncio.sleep(0)
            assert not load_task.done()

            release_text.set()
            assert await update_task is True
            assert await load_task is True

        asyncio.run(_exercise())


def test_registry_freshness_changes_at_cache_expiry(csv_manager, monkeypatch):
    now = datetime(2026, 10, 5, tzinfo=UTC)
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)
    csv_manager._initialized = True
    csv_manager._stations_cache = {"1": {"id": "1"}}
    csv_manager._last_update = now - timedelta(hours=24) + timedelta(seconds=1)

    snapshot = asyncio.run(csv_manager.async_ensure_registry(allow_stale=False))
    assert snapshot.is_stale is False
    assert csv_manager.registry_status()["is_stale"] is False

    now += timedelta(seconds=1)
    snapshot = asyncio.run(csv_manager.async_ensure_registry(allow_stale=True))
    assert snapshot.is_stale is True
    assert csv_manager.registry_status()["is_stale"] is True
    with pytest.raises(RegistryUnavailableError, match="stale"):
        asyncio.run(csv_manager.async_ensure_registry(allow_stale=False))


def test_registry_snapshot_reuse_and_replacement(csv_manager, monkeypatch):
    now = datetime(2026, 10, 5, tzinfo=UTC)
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)
    csv_manager._initialized = True
    csv_manager._last_update = now
    csv_manager._stations_cache = {"1": {"id": "1", "name": "Original"}}
    first = asyncio.run(csv_manager.async_ensure_registry())
    second = asyncio.run(csv_manager.async_ensure_registry())
    assert first.stations is second.stations
    csv_manager._stations_cache = {"1": {"id": "1", "name": "Updated"}}
    third = asyncio.run(csv_manager.async_ensure_registry())
    assert first.stations[0]["name"] == "Original"
    assert third.stations[0]["name"] == "Updated"
    assert first.stations is not third.stations


def test_registry_station_type_suggestions(csv_manager, tmp_path):
    csv_manager._cache_path = str(tmp_path / "cache.json")
    csv_manager._metadata_path = str(tmp_path / "metadata.json")
    csv_manager._stations_cache = {
        "1": StationRecord(id="1", station_type=" Stradale "),
        "2": StationRecord(id="2", station_type="Autostradale"),
        "3": StationRecord(id="3"),
        "4": StationRecord(id="4", station_type="Stradale"),
    }
    assert asyncio.run(csv_manager.async_save_cached_data())
    assert asyncio.run(csv_manager.async_load_cached_data())
    assert csv_manager.registry_station_types() == ("Autostradale", "Stradale")


@pytest.mark.parametrize(
    ("column", "value"),
    [("latitude", "91"), ("longitude", "181"), ("latitude", "NaN"), ("longitude", "inf")],
)
def test_csv_rejects_out_of_range_coordinates(csv_manager, column, value):
    values = ["1", "41", "12"]
    indices = {"id": 0, "latitude": 1, "longitude": 2}
    values[indices[column]] = value
    assert csv_manager._parse_station_values(values, indices) is None


def test_station_lookup_cannot_modify_shared_registry(csv_manager):
    record = StationRecord(id="1", name="Original")
    csv_manager._stations_cache = {"1": record}
    station = csv_manager.get_station_by_id("1")
    assert station is record
    with pytest.raises(TypeError):
        station["name"] = "Changed"
    assert csv_manager.get_station_by_id("1")["name"] == "Original"


def test_update_logs_exception_type_for_empty_timeout_error(tmp_path, caplog):
    hass = MagicMock()
    hass.config.path.return_value = str(tmp_path / "unused")
    csv_manager = CSVStationManager(hass)
    csv_manager.session = FakeCSVSession(TimeoutError())

    with caplog.at_level("ERROR"):
        assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False

    timeout = csv_manager.session.calls[0][1]["timeout"]
    assert timeout.total == 60
    assert timeout.connect == csv_module.CSV_CONNECT_TIMEOUT_SECONDS
    assert "Error updating CSV data: TimeoutError" in caplog.text


def test_failed_initialize_applies_cooldown_and_resets_on_clear_or_expiry(csv_manager, monkeypatch):
    now = 1000.0
    monkeypatch.setattr(csv_module.time, "monotonic", lambda: now)
    csv_manager._async_initialize = AsyncMock(return_value=False)

    assert asyncio.run(csv_manager.async_initialize()) is False
    assert asyncio.run(csv_manager.async_initialize()) is False
    csv_manager._async_initialize.assert_awaited_once()

    now += csv_module.CSV_INIT_RETRY_COOLDOWN_SECONDS
    assert asyncio.run(csv_manager.async_initialize()) is False
    assert csv_manager._async_initialize.await_count == 2

    csv_manager._async_remove_legacy_csv_files = AsyncMock()
    assert asyncio.run(csv_manager.async_clear_cache()) is True
    csv_manager._async_initialize.return_value = True
    assert asyncio.run(csv_manager.async_initialize()) is True
    assert csv_manager._async_initialize.await_count == 3


def test_update_handles_unicode_decode_error_and_marks_initialized_on_success(
    tmp_path, monkeypatch
):
    now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
    hass = MagicMock()
    hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
    hass.async_add_executor_job.side_effect = _run_in_executor
    (tmp_path / ".storage").mkdir()
    csv_manager = CSVStationManager(hass)
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)

    class _BadEncodingResponse(FakeCSVResponse):
        async def text(self):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    csv_manager.session = FakeCSVSession(_BadEncodingResponse(status=200))
    assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is False
    assert csv_manager._initialized is False

    csv_manager.session = FakeCSVSession(
        FakeCSVResponse(status=200, text="\n".join(PIPE_CSV_LINES))
    )
    assert asyncio.run(csv_manager.async_update_csv_data(force_update=True)) is True
    assert csv_manager._initialized is True


def test_save_cache_data_returns_false_when_sidecar_write_fails(tmp_path):
    hass = MagicMock()
    hass.config.path.side_effect = lambda *parts: str(tmp_path.joinpath(*parts))
    hass.async_add_executor_job.side_effect = _run_in_executor
    (tmp_path / ".storage").mkdir()
    csv_manager = CSVStationManager(hass)
    csv_manager._async_save_metadata = AsyncMock(return_value=False)

    data = csv_manager._build_cache_data(
        stations_cache={"1": StationRecord(id="1")},
        last_update=datetime(2026, 6, 1, 8, 30, tzinfo=UTC),
        separator="|",
        csv_etag='"etag-1"',
        csv_last_modified=None,
    )
    assert asyncio.run(csv_manager._async_save_cache_data(data)) is False


def test_station_record_mapping_with_only_known_fields():
    source = {"id": "1", "name": None}
    assert dict(StationRecord.from_mapping(source)) == source


def test_station_record_mapping_round_trip():
    from dataclasses import FrozenInstanceError

    source = {"id": "1", "name": None, "legacy": [1, 2]}
    record = StationRecord.from_mapping(source)
    assert record.to_dict() == source
    assert dict(record) == source
    assert len(record) == 3
    assert record["name"] is None
    assert record["legacy"] == [1, 2]
    assert record.get("name", "fallback") is None
    assert record.get("brand", "fallback") == "fallback"
    assert record.get("legacy") == [1, 2]
    assert record.get("unknown", "fallback") == "fallback"
    assert "brand" not in record
    with pytest.raises(KeyError):
        _ = record["brand"]
    with pytest.raises(KeyError):
        _ = record["unknown"]
    with pytest.raises(FrozenInstanceError):
        record.name = "changed"
    assert StationRecord.from_mapping(json.loads(json.dumps(record.to_dict()))).to_dict() == source


def test_eviction_preserves_pins_and_types_and_reloads(csv_manager, tmp_path):
    csv_manager._cache_path = str(tmp_path / "cache.json")
    csv_manager._metadata_path = str(tmp_path / "metadata.json")
    csv_manager._stations_cache = {"1": StationRecord(id="1", station_type="Stradale")}
    assert asyncio.run(csv_manager.async_save_cached_data())
    assert asyncio.run(csv_manager.async_load_cached_data())
    csv_manager._initialized = True
    assert csv_manager.get_station_by_id("1") is not None
    asyncio.run(csv_manager.async_evict_full_registry())
    assert csv_manager.is_data_available()
    assert csv_manager.get_station_by_id("1") is not None
    assert csv_manager.registry_station_types() == ("Stradale",)

    async def reload():
        csv_manager._stations_cache = {"1": StationRecord(id="1")}
        return True

    csv_manager._async_load_cached_data = reload
    assert len(asyncio.run(csv_manager.async_ensure_registry()).stations) == 1


def test_eviction_reload_failure(csv_manager):
    csv_manager._initialized = True
    csv_manager._async_load_cached_data = AsyncMock(return_value=False)
    with pytest.raises(RegistryUnavailableError):
        asyncio.run(csv_manager.async_ensure_registry())


def test_absent_station_survives_eviction_and_reload_until_cache_clear(
    csv_manager, tmp_path, monkeypatch
):
    csv_manager._cache_path = str(tmp_path / "cache.json")
    csv_manager._metadata_path = str(tmp_path / "metadata.json")
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: datetime(2026, 6, 1, tzinfo=UTC))
    monkeypatch.setattr(csv_module.dt_util, "parse_datetime", datetime.fromisoformat)

    async def run():
        csv_manager.session = FakeCSVSession(FakeCSVResponse(text="\n".join(PIPE_CSV_LINES)))
        assert await csv_manager.async_update_csv_data(force_update=True)
        assert csv_manager.get_station_by_id("11111") is None
        await csv_manager.async_evict_full_registry()

        assert csv_manager.is_data_available("11111")
        assert not csv_manager.is_data_available()
        assert csv_manager.get_station_by_id("99999") is None
        assert not csv_manager.is_data_available("99999")
        csv_manager.hass.async_add_executor_job.reset_mock()
        assert await csv_manager.async_initialize(station_id="11111")
        assert csv_manager.get_station_by_id("11111") is None
        csv_manager.hass.async_add_executor_job.assert_not_called()

        assert await csv_manager.async_load_cached_data()
        await csv_manager.async_evict_full_registry()
        assert csv_manager.is_data_available("11111")
        assert await csv_manager.async_clear_cache()
        assert not csv_manager.is_data_available("11111")

    asyncio.run(run())


@pytest.mark.parametrize(
    ("version", "cache_version"),
    [("1.0", "3.0"), ("3.0", "1.0"), ("3.0", "3.0")],
)
def test_metadata_version_is_checked_before_loading_registry(
    csv_manager, tmp_path, version, cache_version
):
    metadata = tmp_path / "metadata.json"
    cache = tmp_path / "cache.json"
    metadata.write_text(json.dumps({"version": version, "csv_etag": "metadata"}))
    cache.write_text(
        json.dumps(
            {"version": cache_version, "csv_etag": "cache", "fields": ["id"], "stations": []}
        )
    )
    csv_manager._metadata_path = str(metadata)
    csv_manager._cache_path = str(cache)

    compatible = version == cache_version == csv_module.CACHE_VERSION
    assert asyncio.run(csv_manager.async_load_cached_data()) is compatible
    paths = [call.args[1] for call in csv_manager.hass.async_add_executor_job.call_args_list]
    assert paths == ([str(metadata), str(cache)] if version == "3.0" else [str(metadata)])
    assert csv_manager._csv_etag == ("metadata" if compatible else None)


def test_idle_eviction_resets_after_search_and_update(csv_manager, tmp_path, monkeypatch):
    timers = []

    def call_later(hass, delay, callback):
        assert hass is csv_manager.hass
        assert delay == 300
        cancel = MagicMock()
        timers.append((callback, cancel))
        return cancel

    monkeypatch.setattr(csv_module, "async_call_later", call_later)
    cache = tmp_path / "cache.json"
    cache.write_text(
        json.dumps({"version": csv_module.CACHE_VERSION, "fields": ["id"], "stations": [["1"]]})
    )
    csv_manager._cache_path = str(cache)

    async def run():
        assert await csv_manager.async_load_cached_data()
        csv_manager._initialized = True
        original = csv_manager.get_station_by_id("1")
        await csv_manager.async_ensure_registry()
        assert csv_manager._snapshot_cache is not None
        timers[0][1].assert_called_once()
        csv_manager._async_update_csv_data = AsyncMock(return_value=True)
        assert await csv_manager.async_update_csv_data()
        timers[1][1].assert_called_once()
        csv_manager._stations_cache["1"] = StationRecord(id="1", name="Updated")
        removed_station = StationRecord(id="3")
        csv_manager._pinned_stations["3"] = removed_station
        await timers[0][0](datetime.now(UTC))
        assert csv_manager.registry_status()["station_count"] == 1
        await timers[2][0](datetime.now(UTC))
        assert csv_manager._stations_cache == {}
        assert csv_manager.registry_status()["station_count"] == 1
        assert csv_manager._snapshot_cache is None
        assert csv_manager._snapshot_source is None
        assert csv_manager.get_station_by_id("1") is not original
        assert csv_manager.get_station_by_id("1")["name"] == "Updated"
        assert csv_manager.get_station_by_id("3") is None
        await csv_manager.async_evict_full_registry()
        assert csv_manager.is_data_available("1")
        assert not csv_manager.is_data_available("2")
        assert await csv_manager.async_initialize(station_id="2")
        assert csv_manager.registry_status()["station_count"] == 1
        csv_manager.async_close()
        timers[3][1].assert_called_once()
        await timers[3][0](datetime.now(UTC))
        await csv_manager.async_ensure_registry()
        assert len(timers) == 4

    asyncio.run(run())


def test_registry_timestamp_listener_tracks_updates_load_and_clear(tmp_path, monkeypatch):
    now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
    hass = MagicMock()
    hass.config.path.side_effect = lambda *parts: str(tmp_path / parts[-1])
    hass.async_add_executor_job.side_effect = _run_in_executor
    manager = CSVStationManager(hass)
    updates = []
    unsubscribe = manager.async_add_listener(lambda: updates.append(manager.last_update))
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(csv_module.dt_util, "parse_datetime", datetime.fromisoformat)

    async def run():
        manager.session = FakeCSVSession(FakeCSVResponse(text="\n".join(PIPE_CSV_LINES)))
        assert await manager.async_update_csv_data(force_update=True)
        assert updates == [now]
        metadata = await asyncio.to_thread(csv_module._load_json_file_sync, manager._metadata_path)
        assert metadata["station_types"] == ["Autostradale", "Stradale"]
        await manager.async_evict_full_registry()
        now_304 = now + timedelta(hours=1)
        monkeypatch.setattr(csv_module.dt_util, "now", lambda: now_304)
        manager.session = FakeCSVSession(FakeCSVResponse(status=304))
        assert await manager.async_update_csv_data(force_update=True)
        assert updates == [now, now_304]
        metadata = await asyncio.to_thread(csv_module._load_json_file_sync, manager._metadata_path)
        assert metadata["station_count"] == 2
        restored_manager = CSVStationManager(hass)
        assert await restored_manager.async_load_metadata()
        assert restored_manager.registry_station_types() == ("Autostradale", "Stradale")
        assert not restored_manager._stations_cache
        assert await manager.async_load_cached_data()
        assert updates == [now, now_304, now_304]
        assert await manager.async_clear_cache()
        assert updates == [now, now_304, now_304, None]
        unsubscribe()
        assert await manager.async_clear_cache()
        assert updates == [now, now_304, now_304, None]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("registry_metadata", "station_types"),
    [
        ({}, ()),
        (
            {"station_count": 22000, "station_types": [" Autostradale ", "  ", "", "Stradale"]},
            ("Autostradale", "Stradale"),
        ),
    ],
)
def test_load_metadata_reads_only_sidecar(
    csv_manager, tmp_path, monkeypatch, registry_metadata, station_types
):
    now = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
    monkeypatch.setattr(csv_module.dt_util, "parse_datetime", datetime.fromisoformat)
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)
    metadata = tmp_path / "metadata.json"
    metadata.write_text(
        json.dumps(
            {
                "version": csv_module.CACHE_VERSION,
                "last_update": now.isoformat(),
                "csv_separator": ";",
                "csv_etag": '"abc"',
                "csv_last_modified": "today",
                **registry_metadata,
            }
        )
    )
    csv_manager._metadata_path = str(metadata)
    listener = MagicMock()
    csv_manager.async_add_listener(listener)

    assert asyncio.run(csv_manager.async_load_metadata())
    assert asyncio.run(csv_manager.async_load_metadata())
    csv_manager.hass.async_add_executor_job.assert_called_once_with(
        csv_module._load_json_file_sync, str(metadata)
    )
    listener.assert_called_once_with()
    assert csv_manager.last_update == now
    assert csv_manager.registry_status()["station_count"] == registry_metadata.get(
        "station_count", 0
    )
    assert csv_manager.registry_station_types() == station_types
    assert csv_manager._detected_separator == ";"
    assert csv_manager._csv_etag == '"abc"'
    assert csv_manager._csv_last_modified == "today"
    assert not csv_manager._stations_cache
    assert not csv_manager._initialized


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "{corrupt",
        "[]",
        '{"version": "outdated"}',
        {"last_update": "invalid"},
        {"last_update": None},
        {"station_count": True},
        {"station_count": -1},
        {"station_types": None},
        {"station_types": "Stradale"},
        {"station_types": ["Stradale", 1]},
    ],
)
def test_load_metadata_ignores_missing_or_invalid_sidecar(
    csv_manager, tmp_path, monkeypatch, caplog, payload
):
    monkeypatch.setattr(csv_module.dt_util, "parse_datetime", datetime.fromisoformat)
    metadata = tmp_path / "metadata.json"
    csv_manager._metadata_path = str(metadata)
    if isinstance(payload, dict):
        payload = json.dumps(
            {
                "version": csv_module.CACHE_VERSION,
                "last_update": "2026-06-01T08:30:00+00:00",
                **payload,
            }
        )
    if payload is not None:
        metadata.write_text(payload)

    assert not asyncio.run(csv_manager.async_load_metadata())
    assert csv_manager.last_update is None
    assert csv_manager.registry_status()["station_count"] == 0
    assert not caplog.records


def test_csv_refresh_prunes_removed_pins(csv_manager, tmp_path, monkeypatch):
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: datetime(2026, 6, 1, tzinfo=UTC))
    csv_manager._cache_path = str(tmp_path / "cache.json")
    csv_manager._metadata_path = str(tmp_path / "metadata.json")

    async def run():
        csv_manager.session = FakeCSVSession(FakeCSVResponse(text="\n".join(PIPE_CSV_LINES)))
        assert await csv_manager.async_update_csv_data(force_update=True)
        retained = csv_manager.get_station_by_id("12345")
        assert csv_manager.get_station_by_id("67890") is not None
        assert csv_manager.get_station_by_id("99999") is None
        await csv_manager.async_evict_full_registry()
        assert csv_manager.registry_status()["station_count"] == 2
        assert csv_manager.is_data_available("99999")

        csv_manager.session = FakeCSVSession(FakeCSVResponse(text="\n".join(PIPE_CSV_LINES[:3])))
        assert await csv_manager.async_update_csv_data(force_update=True)
        assert csv_manager.get_station_by_id("67890") is None
        assert csv_manager.get_station_by_id("12345") is not retained
        cache = await asyncio.to_thread(csv_module._load_json_file_sync, csv_manager._cache_path)
        assert cache["station_count"] == 1
        await csv_manager.async_evict_full_registry()
        assert csv_manager.registry_status()["station_count"] == 1
        assert not csv_manager.is_data_available("99999")

    asyncio.run(run())


def test_load_cache_with_extra_fields(csv_manager, tmp_path):
    cache = tmp_path / "cache.json"
    cache.write_text(
        json.dumps(
            {
                "version": "3.0",
                "fields": ["custom", "id", "brand", "operator"],
                "stations": [["extra", "1", None, None]],
                "missing_fields": {"1": [3]},
            }
        ),
        encoding="utf-8",
    )
    csv_manager._cache_path = str(cache)

    assert asyncio.run(csv_manager.async_load_cached_data())
    assert dict(csv_manager._stations_cache["1"]) == {"id": "1", "brand": None, "custom": "extra"}


@pytest.mark.parametrize("has_sidecar", [False, True])
def test_initialize_migrates_v2_cache_without_csv_download(
    csv_manager, tmp_path, monkeypatch, has_sidecar
):
    cache = tmp_path / "cache.json"
    metadata = tmp_path / "metadata.json"
    csv_manager._cache_path = str(cache)
    csv_manager._metadata_path = str(metadata)
    now = datetime(2026, 6, 1, tzinfo=UTC)
    monkeypatch.setattr(csv_module.dt_util, "parse_datetime", datetime.fromisoformat)
    monkeypatch.setattr(csv_module.dt_util, "now", lambda: now)
    old_metadata = {
        "version": "2.0",
        "last_update": now.isoformat(),
        "station_count": 2,
        "station_types": ["Stradale"],
        "csv_separator": ";",
        "csv_etag": '"old"',
        "csv_last_modified": "Mon, 01 Jun 2026 00:00:00 GMT",
    }
    expected = {
        "1": {"id": "1", "brand": None, "station_type": "Stradale", "custom": ["È"]},
        "2": {"id": "2", "latitude": 42.5},
    }
    cache.write_text(
        json.dumps({**old_metadata, "stations": {"1": expected["1"], "2": {"latitude": 42.5}}})
    )
    if has_sidecar:
        metadata.write_text(json.dumps(old_metadata))
        assert asyncio.run(csv_manager.async_load_metadata())
        assert not csv_manager._stations_cache
        assert csv_manager.last_update == now
        assert csv_manager.registry_status()["station_count"] == 2
        assert csv_manager.registry_station_types() == ("Stradale",)
        assert csv_manager._csv_etag == old_metadata["csv_etag"]
        assert csv_manager._csv_last_modified == old_metadata["csv_last_modified"]
    session = FakeCSVSession(AssertionError("Registry must load without a network request"))
    csv_manager.session = session

    def registry_hash(stations):
        return hashlib.sha256(
            json.dumps(stations, sort_keys=True, ensure_ascii=False, default=dict).encode()
        ).hexdigest()

    assert asyncio.run(csv_manager.async_initialize())
    assert not session.calls
    assert csv_manager._stations_cache == expected
    assert registry_hash(csv_manager._stations_cache) == registry_hash(expected)
    payload = json.loads(cache.read_text())
    expected_metadata = {**old_metadata, "version": "3.0"}
    assert json.loads(metadata.read_text()) == expected_metadata
    assert {key: payload[key] for key in expected_metadata} == expected_metadata
    assert len(payload["stations"]) == 2
    assert all(isinstance(row, list) for row in payload["stations"])
    fields = payload["fields"]
    assert fields.index("brand") not in payload["missing_fields"]["1"]
    assert fields.index("brand") in payload["missing_fields"]["2"]
    assert fields.index("custom") in payload["missing_fields"]["2"]

    csv_manager._stations_cache.clear()
    assert asyncio.run(csv_manager.async_load_cached_data())
    assert csv_manager._stations_cache == expected
    assert registry_hash(csv_manager._stations_cache) == registry_hash(expected)


@pytest.mark.parametrize(
    "stations", [None, [], {"": {}}, {"1": []}, {"1": {"id": "2"}}, {"1": {"id": 1}}]
)
def test_invalid_v2_cache_is_rejected(csv_manager, tmp_path, caplog, stations):
    cache = tmp_path / "cache.json"
    csv_manager._cache_path = str(cache)
    csv_manager._metadata_path = str(tmp_path / "metadata.json")
    payload = {"version": "2.0", "stations": stations}
    cache.write_text(json.dumps(payload))

    assert not asyncio.run(csv_manager.async_load_cached_data())
    assert not csv_manager._stations_cache
    assert json.loads(cache.read_text()) == payload
    assert "Error loading cached data" in caplog.text


@pytest.mark.parametrize("failed_file", ["cache.json", "metadata.json"])
def test_v2_cache_load_survives_failed_rewrite(
    csv_manager, tmp_path, monkeypatch, caplog, failed_file
):
    monkeypatch.setattr(csv_module.dt_util, "parse_datetime", datetime.fromisoformat)
    cache = tmp_path / "cache.json"
    metadata = tmp_path / "metadata.json"
    csv_manager._cache_path = str(cache)
    csv_manager._metadata_path = str(metadata)
    legacy_metadata = {"version": "2.0", "last_update": "2026-06-01T00:00:00+00:00"}
    stations = {"1": {"id": "1"}}
    cache.write_text(json.dumps({**legacy_metadata, "stations": stations}))
    metadata.write_text(json.dumps(legacy_metadata))
    write = csv_module._write_json_file_atomic_sync

    def fail_write(path, data):
        if Path(path).name == failed_file:
            raise OSError("read-only")
        write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(csv_module, "_write_json_file_atomic_sync", fail_write)
        assert asyncio.run(csv_manager.async_load_cached_data())
        assert csv_manager._stations_cache == stations
        assert "Could not rewrite v2 station cache" in caplog.text
        assert json.loads((tmp_path / failed_file).read_text())["version"] == "2.0"

    csv_manager._stations_cache.clear()
    assert asyncio.run(csv_manager.async_load_cached_data())
    assert csv_manager._stations_cache == stations
    assert json.loads(cache.read_text())["version"] == "3.0"
    assert json.loads(metadata.read_text())["version"] == "3.0"
