"""Validation shared by discovery, registry parsing and station metadata."""

from __future__ import annotations

import pytest

from custom_components.osservaprezzi_carburanti.data_helpers import (
    as_coordinate,
    clean_text,
    fuel_display_name,
    fuel_family,
    fuel_unit,
    is_suspect_price,
    matches_fuel_family,
    normalize_brand,
    normalize_service_mode,
    parse_coordinate,
    station_detail_url,
    station_display_name,
)


@pytest.mark.parametrize("value", [True, "42", float("nan"), float("inf"), -91, 10**1000])
def test_strict_coordinates_reject_invalid_values(value):
    assert as_coordinate(value, -90, 90) is None


@pytest.mark.parametrize(("value", "expected"), [(0, 0), (-90, -90), (90.0, 90.0)])
def test_strict_coordinates_accept_boundaries(value, expected):
    assert as_coordinate(value, -90, 90) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("41,9", 41.9),
        (12, 12),
        (True, None),
        ("invalid", None),
        ("181", None),
    ],
)
def test_external_coordinates_support_decimal_comma(value, expected):
    assert parse_coordinate(value, -180, 180) == expected


@pytest.mark.parametrize(
    ("station", "expected"),
    [
        ({"nomeImpianto": "  Nome  ", "name": "Fallback"}, "Nome"),
        ({"nomeImpianto": "", "name": "  CSV "}, "CSV"),
        ({"nomeImpianto": 12, "name": None}, "ID"),
    ],
)
def test_station_display_name_prioritizes_valid_names(station, expected):
    assert station_display_name(station, "ID") == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("gpl", "GPL"),
        ("gnl", "GNL"),
        ("hvo diesel", "HVO Diesel"),
        ("hvolution", "HVOlution"),
        ("benzina_e10", "Benzina E10"),
        ("Gnc l-gnc ssp b100 xtl h2 e85 gp", "GNC L-GNC SSP B100 XTL H2 E85 GP"),
        ("hi-q v-power adblue", "Hi-Q V-Power AdBlue"),
    ],
)
def test_fuel_names_preserve_acronyms(value, expected):
    assert fuel_display_name(value) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("gnl", "€/kg"),
        ("L-GNC", "€/kg"),
        ("LNG", "€/kg"),
        ("Biometano", "€/kg"),
        ("Gas_naturale_METANO", "€/kg"),
        ("CNGpremium", "€/kg"),
        ("Benzina", "€/L"),
        ("GPL", "€/L"),
        ("Xmetano", "€/L"),
    ],
)
def test_fuel_unit(name, expected):
    assert fuel_unit(name) == expected


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("SERVITO", "served"),
        ("served", "served"),
        ("SELF", "self"),
    ],
)
def test_normalize_service_mode(mode, expected):
    assert normalize_service_mode(mode) == expected


@pytest.mark.parametrize(
    ("name", "expected_family"),
    [
        ("HVO100", "diesel"),
        ("DieselMax", "diesel"),
        ("V-Power Diesel", "diesel"),
        ("Super Diesel", "diesel"),
        ("B100", "diesel"),
        ("XTL", "diesel"),
        ("GTL", "diesel"),
        ("V-Power", "petrol"),
        ("Blue Super", "petrol"),
        ("SSP", "petrol"),
        ("E85", "petrol"),
        ("L-GNC", "methane"),
        ("GPL", "lpg"),
        ("AdBlue", "other"),
    ],
)
def test_fuel_family_classification(name, expected_family):
    assert fuel_family(name) == expected_family
    if expected_family != "other":
        assert matches_fuel_family(name, expected_family) is True
    assert matches_fuel_family("V-Power Diesel", "petrol") is False


def test_text_brand_acronyms_suspect_and_detail_url():
    assert clean_text("  Via   Roma  1 ") == "Via Roma 1"
    assert clean_text("NULL") is None
    assert normalize_brand("PompeBianche") == "Pompe Bianche"
    assert fuel_display_name("HVO100 DieselMax Benzina WR 100 HiQ") == (
        "HVO100 DieselMax Benzina WR 100 HiQ"
    )
    assert is_suspect_price(15.0, "H2") is False
    assert is_suspect_price(15.0, "Benzina") is True
    assert station_detail_url("12/34").endswith("/12%2F34")
