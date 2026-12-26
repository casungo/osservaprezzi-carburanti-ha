"""Tests for local nearby-station discovery."""

from __future__ import annotations

import pytest

from custom_components.osservaprezzi_carburanti.discovery import (
    find_nearby_stations,
    find_stations_by_area,
)


def test_find_nearby_stations_distance_matches_geodesic_ground_truth() -> None:
    candidates = find_nearby_stations(
        [
            {"id": "1", "name": "One degree north", "latitude": 42.9, "longitude": 12.5},
            {"id": "2", "name": "Half degree north", "latitude": 42.4, "longitude": 12.5},
        ],
        latitude=41.9,
        longitude=12.5,
        radius_km=200,
        limit=20,
    )

    by_id = {candidate.station_id: candidate for candidate in candidates}
    assert by_id["1"].distance_km == pytest.approx(111.19, abs=0.5)
    assert by_id["2"].distance_km == pytest.approx(55.60, abs=0.5)


def test_find_nearby_stations_filters_sorts_and_limits() -> None:
    stations = [
        {
            "id": "20",
            "name": "Far",
            "latitude": 41.92,
            "longitude": 12.50,
        },
        {
            "id": "10",
            "name": "Near B",
            "latitude": 41.9005,
            "longitude": 12.50,
        },
        {
            "id": "2",
            "name": "Near A",
            "latitude": 41.9005,
            "longitude": 12.50,
        },
        {
            "id": "outside",
            "name": "Outside",
            "latitude": 42.5,
            "longitude": 12.5,
        },
        {
            "id": None,
            "name": "Missing ID",
            "latitude": 41.9,
            "longitude": 12.5,
        },
    ]

    candidates = find_nearby_stations(
        stations,
        latitude=41.9,
        longitude=12.5,
        radius_km=5,
        limit=2,
    )

    assert [candidate.station_id for candidate in candidates] == ["2", "10"]
    assert all(candidate.distance_km < 0.1 for candidate in candidates)


def test_find_nearby_stations_sorts_non_numeric_ids() -> None:
    candidates = find_nearby_stations(
        [
            {"id": "beta", "name": "Same", "latitude": 41.9, "longitude": 12.5},
            {"id": "alpha", "name": "Same", "latitude": 41.9, "longitude": 12.5},
        ],
        latitude=41.9,
        longitude=12.5,
        radius_km=2,
        limit=20,
    )

    assert [candidate.station_id for candidate in candidates] == ["alpha", "beta"]


def test_find_nearby_stations_preserves_display_metadata() -> None:
    candidates = find_nearby_stations(
        [
            {
                "id": "123",
                "name": "Station",
                "brand": "Brand",
                "address": "Via Roma 1",
                "municipality": "Roma",
                "province": "RM",
                "station_type": "Stradale",
                "latitude": 41.9,
                "longitude": 12.5,
            }
        ],
        latitude=41.9,
        longitude=12.5,
        radius_km=2,
        limit=20,
    )

    assert len(candidates) == 1
    assert candidates[0].brand == "Brand"
    assert candidates[0].address == "Via Roma 1"
    assert candidates[0].municipality == "Roma"
    assert candidates[0].province == "RM"
    assert candidates[0].station_type == "Stradale"
    assert candidates[0].distance_km == 0


def test_find_nearby_stations_rejects_invalid_inputs_and_rows() -> None:
    invalid_rows = [
        {"id": "missing-coordinates"},
        {"id": "", "latitude": 41.9, "longitude": 12.5},
        {"id": "string", "latitude": "41.9", "longitude": 12.5},
    ]
    assert (
        find_nearby_stations(invalid_rows, latitude=41.9, longitude=12.5, radius_km=5, limit=20)
        == ()
    )


def test_find_nearby_stations_keeps_coordinate_validation_numeric_only() -> None:
    valid_station = [{"id": "1", "latitude": 41.9, "longitude": 12.5}]
    query = {"latitude": 41.9, "longitude": 12.5, "radius_km": 5, "limit": 20}
    for invalid in (
        {"latitude": "41.9"},
        {"longitude": "12.5"},
        {"radius_km": 0},
        {"limit": True},
    ):
        assert find_nearby_stations(valid_station, **(query | invalid)) == (), invalid


@pytest.mark.parametrize("radius_km", [float("nan"), float("inf")])
def test_find_nearby_stations_rejects_non_finite_radius(radius_km: float) -> None:
    assert (
        find_nearby_stations(
            [{"id": "1", "latitude": 41.9, "longitude": 12.5}],
            latitude=41.9,
            longitude=12.5,
            radius_km=radius_km,
            limit=20,
        )
        == ()
    )


def test_nearby_filters_are_case_and_accent_insensitive() -> None:
    stations = [
        {
            "id": "1",
            "name": "Stazione Città",
            "operator": "Gestore Élite",
            "station_type": "Autostradale",
            "latitude": 41.9,
            "longitude": 12.5,
        },
        {
            "id": "2",
            "name": "Altro",
            "station_type": "Stradale",
            "latitude": 41.9,
            "longitude": 12.5,
        },
    ]

    candidates = find_nearby_stations(
        stations,
        latitude=41.9,
        longitude=12.5,
        radius_km=2,
        limit=20,
        text_filter="elite",
        station_type="AUTOSTRADA",
    )

    assert [candidate.station_id for candidate in candidates] == ["1"]


def test_find_stations_by_area_filters_sorts_and_limits() -> None:
    stations = [
        {
            "id": "20",
            "name": "Zeta",
            "brand": "Blu",
            "municipality": "Città di Castello",
            "province": "Perugia",
            "station_type": "Stradale",
        },
        {
            "id": "2",
            "name": "Alfa",
            "address": "Via Blu 1",
            "municipality": "Citta di Castello",
            "province": "PG",
            "station_type": "Stradale",
        },
        {
            "id": "3",
            "name": "Excluded",
            "municipality": "Perugia",
            "province": "PG",
            "station_type": "Autostradale",
        },
        {
            "id": "4",
            "name": "Wrong province",
            "brand": "Blu",
            "municipality": "Citta di Castello",
            "province": "TR",
            "station_type": "Stradale",
        },
        {
            "id": "5",
            "name": "Wrong text",
            "municipality": "Citta di Castello",
            "province": "PG",
            "station_type": "Stradale",
        },
        {
            "id": "6",
            "name": "Blu wrong type",
            "municipality": "Citta di Castello",
            "province": "PG",
            "station_type": "Impianto nautico",
        },
    ]

    candidates = find_stations_by_area(
        stations,
        municipality="citta di castello",
        province="PG",
        text_filter="blu",
        station_type="strada",
        limit=1,
    )

    assert [candidate.station_id for candidate in candidates] == ["2"]
    assert candidates[0].distance_km is None


def test_find_stations_by_area_supports_province_and_non_numeric_ids() -> None:
    candidates = find_stations_by_area(
        [
            {
                "id": "beta",
                "name": "Same",
                "municipality": "Roma",
                "province": "RM",
            },
            {
                "id": "alpha",
                "name": "Same",
                "municipality": "Roma",
                "province": "RM",
            },
            {
                "id": None,
                "name": "Missing",
                "municipality": "Roma",
                "province": "RM",
            },
        ],
        municipality="",
        province="rm",
        limit=20,
    )

    assert [candidate.station_id for candidate in candidates] == ["alpha", "beta"]


def test_find_stations_by_area_requires_a_filter_and_valid_limit() -> None:
    valid_station = [{"id": "1", "name": "Roma Centro", "municipality": "Roma"}]
    assert find_stations_by_area(valid_station, municipality="", limit=20) == ()
    for bad_limit in (0, True):
        assert find_stations_by_area(valid_station, municipality="Roma", limit=bad_limit) == ()


def test_area_candidate_uses_id_as_missing_name_and_normalizes_empty_metadata() -> None:
    candidates = find_stations_by_area(
        [
            {
                "id": 42,
                "name": "",
                "brand": "",
                "municipality": "Roma",
            }
        ],
        municipality="Roma",
        limit=20,
    )

    assert candidates[0].name == "42"
    assert candidates[0].brand is None


def test_bounding_box_wraps_longitude_and_retains_polar_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.osservaprezzi_carburanti import discovery

    original = discovery.haversine_distance_km
    calls = []

    def distance(*args: float) -> float:
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(discovery, "haversine_distance_km", distance)
    stations = [
        {"id": "near", "latitude": 0, "longitude": -179.9},
        {"id": "diagonal", "latitude": 0.2, "longitude": 179.7},
        {"id": "far_lon", "latitude": 0, "longitude": 170},
        {"id": "far_lat", "latitude": 10, "longitude": 179.9},
    ]
    result = find_nearby_stations(stations, latitude=0, longitude=179.9, radius_km=30, limit=10)
    assert [station.station_id for station in result] == ["near"]
    assert len(calls) == 2

    result = find_nearby_stations(
        [{"id": "pole", "latitude": 89.99, "longitude": 180}],
        latitude=89.99,
        longitude=0,
        radius_km=5,
        limit=10,
    )
    assert [station.station_id for station in result] == ["pole"]


@pytest.mark.parametrize(
    ("municipality", "province", "expected"),
    [
        ("forli", " fc ", ("1",)),
        ("forli", None, ("1", "2")),
        (None, "fc", ("1", "3")),
    ],
)
def test_nearby_search_combines_radius_and_area_filters(municipality, province, expected) -> None:
    stations = [
        {
            "id": "1",
            "latitude": 44.22,
            "longitude": 12.04,
            "municipality": "Forlì",
            "province": "FC",
        },
        {
            "id": "2",
            "latitude": 44.22,
            "longitude": 12.04,
            "municipality": "Forlì",
            "province": "RA",
        },
        {
            "id": "3",
            "latitude": 44.22,
            "longitude": 12.04,
            "municipality": "Cesena",
            "province": "FC",
        },
        {
            "id": "4",
            "latitude": 45.22,
            "longitude": 12.04,
            "municipality": "Forlì",
            "province": "FC",
        },
    ]
    candidates = find_nearby_stations(
        stations,
        latitude=44.22,
        longitude=12.04,
        radius_km=5,
        limit=10,
        municipality=municipality,
        province=province,
    )
    assert tuple(candidate.station_id for candidate in candidates) == expected


def test_find_nearby_stations_corridor_keeps_stations_along_the_route() -> None:
    stations = [
        {"id": "on", "name": "On route", "latitude": 41.9, "longitude": 12.9},
        {"id": "side", "name": "Beside route", "latitude": 42.0, "longitude": 12.9},
        {"id": "beyond", "name": "Beyond destination", "latitude": 41.9, "longitude": 14.0},
    ]
    candidates = find_nearby_stations(
        stations,
        latitude=41.9,
        longitude=12.5,
        radius_km=12,
        destination=(41.9, 13.5),
        limit=20,
    )
    assert tuple(candidate.station_id for candidate in candidates) == ("on", "side")
    assert candidates[0].distance_km == pytest.approx(0.0, abs=0.5)
    assert candidates[1].distance_km == pytest.approx(11.1, abs=0.5)


def test_segment_distance_collapses_to_haversine_for_equal_endpoints() -> None:
    from custom_components.osservaprezzi_carburanti.discovery import _segment_distance_km

    distance = _segment_distance_km((41.9, 12.5), (41.9, 12.5), (42.0, 12.5))
    assert distance == pytest.approx(11.1, abs=0.5)


def test_find_nearby_stations_brand_filters_ignore_case_and_accents() -> None:
    stations = [
        {"id": "1", "name": "Esso", "brand": "Esso", "latitude": 41.9, "longitude": 12.5},
        {"id": "2", "name": "IP", "brand": "IP", "latitude": 41.9001, "longitude": 12.5},
    ]
    included = find_nearby_stations(
        stations, latitude=41.9, longitude=12.5, radius_km=5, brands=("esso",), limit=20
    )
    assert tuple(candidate.station_id for candidate in included) == ("1",)
    excluded = find_nearby_stations(
        stations, latitude=41.9, longitude=12.5, radius_km=5, exclude_brands=("ÈSSO",), limit=20
    )
    assert tuple(candidate.station_id for candidate in excluded) == ("2",)


def test_find_nearby_stations_skips_filters_outside_bounding_box_and_radius(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.osservaprezzi_carburanti import discovery
    from custom_components.osservaprezzi_carburanti.models import StationRecord

    seen_ids: list[str] = []
    original_matches = discovery._station_matches_filters

    def tracked_matches(station, **kwargs):
        seen_ids.append(str(station.get("id")))
        return original_matches(station, **kwargs)

    monkeypatch.setattr(discovery, "_station_matches_filters", tracked_matches)

    stations = (
        StationRecord(
            id="inside_match",
            name="Eni Roma",
            brand="Eni",
            station_type="Stradale",
            municipality="Roma",
            province="RM",
            latitude=41.901,
            longitude=12.501,
        ),
        StationRecord(
            id="inside_wrong_brand",
            name="IP Roma",
            brand="IP",
            station_type="Stradale",
            municipality="Roma",
            province="RM",
            latitude=41.902,
            longitude=12.502,
        ),
        StationRecord(
            id="far_north",
            name="Eni Milano",
            brand="Eni",
            station_type="Stradale",
            municipality="Milano",
            province="MI",
            latitude=45.4642,
            longitude=9.19,
        ),
        StationRecord(
            id="far_east",
            name="Eni Bari",
            brand="Eni",
            station_type="Stradale",
            municipality="Bari",
            province="BA",
            latitude=41.9,
            longitude=16.8719,
        ),
        StationRecord(
            id="missing_coords",
            name="Eni No Coords",
            brand="Eni",
            station_type="Stradale",
        ),
    )

    result = find_nearby_stations(
        stations,
        latitude=41.9,
        longitude=12.5,
        radius_km=5,
        limit=10,
        brands=("eni",),
        exclude_brands=("ip",),
        station_type="stradale",
    )

    assert [candidate.station_id for candidate in result] == ["inside_match"]
    assert seen_ids == ["inside_match", "inside_wrong_brand"]

    seen_ids.clear()
    unfiltered = find_nearby_stations(
        stations,
        latitude=41.9,
        longitude=12.5,
        radius_km=5,
        limit=10,
    )
    assert [candidate.station_id for candidate in unfiltered] == [
        "inside_match",
        "inside_wrong_brand",
    ]
    assert seen_ids == []

    seen_ids.clear()
    corridor = find_nearby_stations(
        stations,
        latitude=41.9,
        longitude=12.4,
        destination=(41.9, 12.6),
        radius_km=5,
        limit=10,
        brands=("eni",),
    )
    assert [candidate.station_id for candidate in corridor] == ["inside_match"]
    assert seen_ids == ["inside_match", "inside_wrong_brand"]


def test_corridor_spherical_accuracy_and_with_count_helpers() -> None:
    from custom_components.osservaprezzi_carburanti.discovery import (
        find_nearby_stations_with_count,
        find_stations_by_area_with_count,
    )
    from custom_components.osservaprezzi_carburanti.models import StationRecord

    # Long north-south corridor Bolzano (46.5, 11.35) -> Reggio Calabria (38.1, 15.65)
    # Station ~4.9 km west of Bolzano: midpoint equirectangular would overstate as ~5.25 km (> 5 km),
    # while true spherical distance is ~4.90 km and must be included.
    bolzano_west = StationRecord(
        id="bz",
        name="Bolzano Ovest",
        brand="Eni",
        municipality="Bolzano",
        province="BZ",
        station_type="Stradale",
        latitude=46.5,
        longitude=11.286,
    )
    far_west = StationRecord(
        id="to",
        name="Torino",
        brand="Eni",
        municipality="Torino",
        province="TO",
        station_type="Stradale",
        latitude=45.07,
        longitude=7.68,
    )
    candidates, total = find_nearby_stations_with_count(
        (bolzano_west, far_west),
        latitude=46.5,
        longitude=11.35,
        destination=(38.1, 15.65),
        radius_km=5.0,
        limit=1,
    )
    assert total == 1
    assert [c.station_id for c in candidates] == ["bz"]
    assert candidates[0].distance_km is not None
    assert candidates[0].distance_km == pytest.approx(4.9, abs=0.05)

    # Invalid destination returns empty result cleanly.
    assert find_nearby_stations_with_count(
        (bolzano_west,),
        latitude=46.5,
        longitude=11.35,
        destination=(95.0, 11.0),
        radius_km=5,
        limit=5,
    ) == ((), 0)

    # Area helper returns top-N with exact total count and honors exclude_station_ids + multi-word text.
    top, total_area = find_stations_by_area_with_count(
        (bolzano_west, far_west),
        municipality="",
        text_filter="ovest eni",
        limit=1,
        exclude_station_ids={"to"},
    )
    assert total_area == 1
    assert [c.station_id for c in top] == ["bz"]
