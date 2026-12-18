"""Tests for registry cache encoding and decoding."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.osservaprezzi_carburanti.csv_cache import (
    _decode_station_rows,
    encode_cache,
)
from custom_components.osservaprezzi_carburanti.models import StationRecord


def test_encode_cache_and_decode_roundtrip_with_extra_and_missing_fields() -> None:
    stations = {
        "1": StationRecord.from_mapping(
            {
                "id": "1",
                "name": "Alpha",
                "latitude": 41.9,
                "longitude": 12.5,
                "custom_tag": "vip",
            }
        ),
        "2": StationRecord(
            id="2",
            operator="Op",
            brand="Eni",
            station_type="Stradale",
            name="Beta",
            address="Via Roma 2",
            municipality="Roma",
            province="RM",
            latitude=41.91,
            longitude=12.51,
        ),
    }
    encoded = encode_cache(
        stations_cache=stations,
        last_update=datetime(2026, 12, 18, 1, 0, tzinfo=UTC),
        separator="|",
        csv_etag='"abc"',
        csv_last_modified="Fri, 18 Dec 2026 01:00:00 GMT",
        station_types=("Stradale",),
    )

    assert "custom_tag" in encoded["fields"]
    assert "missing_fields" in encoded
    assert encoded["station_count"] == 2
    decoded = _decode_station_rows(encoded)
    assert decoded["1"]["custom_tag"] == "vip"
    assert "brand" not in decoded["1"]
    assert decoded["2"]["brand"] == "Eni"
    assert "custom_tag" not in decoded["2"]


def test_encode_cache_omits_missing_fields_when_all_columns_present() -> None:
    station = StationRecord(
        id="1",
        operator="Op",
        brand="Eni",
        station_type="Stradale",
        name="Alpha",
        address="Via Roma 1",
        municipality="Roma",
        province="RM",
        latitude=41.9,
        longitude=12.5,
    )
    encoded = encode_cache(
        stations_cache={"1": station},
        last_update=None,
        separator=";",
        csv_etag=None,
        csv_last_modified=None,
        station_types=(),
    )
    assert "missing_fields" not in encoded
    assert encoded["last_update"] is None


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"fields": "id", "stations": []}, "list of strings"),
        ({"fields": ["id", 1], "stations": []}, "list of strings"),
        ({"fields": ["id"], "stations": [], "missing_fields": []}, "must be an object"),
        (
            {"fields": ["id"], "stations": [["1"]], "missing_fields": {"1": "bad"}},
            "must be a list",
        ),
    ],
)
def test_decode_station_rows_rejects_malformed_metadata(payload: dict, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _decode_station_rows(payload)
