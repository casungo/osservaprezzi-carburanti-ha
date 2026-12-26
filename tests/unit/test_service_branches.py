"""Branch tests for service coordinator filtering."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.osservaprezzi_carburanti import price_metadata as price_module
from custom_components.osservaprezzi_carburanti import services as services_module
from custom_components.osservaprezzi_carburanti.const import (
    DOMAIN,
    HUB_UNIQUE_ID,
    SERVICE_CLEAR_CACHE,
    SERVICE_CLEAR_STATION_CACHE,
    SERVICE_COMPARE_STATIONS,
    SERVICE_FORCE_CSV_UPDATE,
    SERVICE_GET_PRICE_HISTORY,
    SERVICE_PREVIEW_STATION,
    SERVICE_REFRESH_PRICES,
    SERVICE_SEARCH_REGISTRY,
)
from custom_components.osservaprezzi_carburanti.runtime import get_domain_data


class _ServiceRegistry:
    """Capture registered service callbacks."""

    def __init__(self) -> None:
        self.handlers = {}
        self.admin_services = set()

    def async_register(self, domain, service, handler, *, admin_only=False, **kwargs) -> None:
        self.handlers[(domain, service)] = handler
        if admin_only:
            self.admin_services.add((domain, service))


def _add_hub(hass, **coordinators):
    stations = {
        key: SimpleNamespace(coordinator=coordinator) for key, coordinator in coordinators.items()
    }
    entry = SimpleNamespace(
        state=services_module.ConfigEntryState.LOADED,
        subentries={},
        runtime_data=SimpleNamespace(stations=stations),
    )
    hass.config_entries = SimpleNamespace(async_entries=lambda domain: [entry])


def test_maintenance_services_require_admin() -> None:
    registry = _ServiceRegistry()
    hass = SimpleNamespace(services=registry)

    services_module.async_register_services(hass)

    assert registry.admin_services == {
        (DOMAIN, SERVICE_CLEAR_CACHE),
        (DOMAIN, SERVICE_CLEAR_STATION_CACHE),
        (DOMAIN, SERVICE_FORCE_CSV_UPDATE),
    }
    assert registry.handlers.keys() - registry.admin_services == {
        (DOMAIN, SERVICE_COMPARE_STATIONS),
        (DOMAIN, SERVICE_GET_PRICE_HISTORY),
        (DOMAIN, SERVICE_PREVIEW_STATION),
        (DOMAIN, SERVICE_REFRESH_PRICES),
        (DOMAIN, SERVICE_SEARCH_REGISTRY),
    }
    assert get_domain_data(hass).services_registered == tuple(
        service for _, service in registry.handlers
    )


def test_refresh_prices_with_blank_station_ids_raises_error() -> None:
    import pytest

    service_registry = _ServiceRegistry()
    hass = SimpleNamespace(
        services=service_registry,
    )
    _add_hub(hass, entry_1=SimpleNamespace(station_id="123"))
    services_module.async_register_services(hass)
    handler = service_registry.handlers[(DOMAIN, services_module.SERVICE_REFRESH_PRICES)]
    with pytest.raises(services_module.ServiceValidationError) as error:
        asyncio.run(handler(SimpleNamespace(data={"station_ids": ["  "]})))
    assert error.value.translation_key == "no_matching_entries"
    assert error.value.translation_domain == DOMAIN


def test_search_registry_nearby_and_invalid_origins(monkeypatch) -> None:
    registry = _ServiceRegistry()
    snapshot = SimpleNamespace(
        stations=({"id": "123", "latitude": 41.901, "longitude": 12.5},),
        updated_at=None,
        is_stale=False,
    )
    manager = SimpleNamespace(async_ensure_registry=AsyncMock(return_value=snapshot))
    monkeypatch.setattr(services_module, "get_shared_csv_manager", lambda hass: manager)
    nearby = Mock(wraps=services_module.find_nearby_stations)
    monkeypatch.setattr(services_module, "find_nearby_stations", nearby)
    hass = SimpleNamespace(
        data={},
        services=registry,
        states=SimpleNamespace(
            get=lambda zone: (
                None
                if zone == "zone.missing"
                else SimpleNamespace(attributes={"latitude": 41.9, "longitude": 12.5})
            )
        ),
        async_add_executor_job=AsyncMock(side_effect=lambda function: function()),
    )
    _add_hub(hass)
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, services_module.SERVICE_SEARCH_REGISTRY)]
    location = {"latitude": 41.9, "longitude": 12.5}
    for data, expected_radius in (
        ({"zone": "zone.home"}, 5.0),
        ({"zone": "zone.home", "location": {"latitude": 0, "longitude": 0, "radius": 500}}, 0.5),
        ({"location": location}, 5.0),
        ({"location": {**location, "radius": float("nan")}}, 5.0),
    ):
        result = asyncio.run(handler(SimpleNamespace(data=data)))
        assert result["results"][0]["distance_km"] == 0.11
        assert nearby.call_args.kwargs["radius_km"] == expected_radius
    result = asyncio.run(
        handler(SimpleNamespace(data={"location": {**location, "radius": 500}, "radius_km": 0.1}))
    )
    assert result["results"] == []
    assert nearby.call_args.kwargs["radius_km"] == 0.1
    for data, translation_key in (
        ({"zone": "zone.missing"}, "zone_not_found"),
        ({"location": {"latitude": 41.9}}, "missing_coordinates"),
    ):
        with pytest.raises(services_module.ServiceValidationError) as error:
            asyncio.run(handler(SimpleNamespace(data=data)))
        assert error.value.translation_domain == DOMAIN
        assert error.value.translation_key == translation_key


def test_compare_stations_ranking_filters_open_distance_and_quantity(monkeypatch) -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(services_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(price_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(price_module.dt_util, "parse_datetime", datetime.fromisoformat)

    class _FakeCoord:
        def __init__(self, data):
            self.data = data
            self.station_id = str(data["station_info"]["id"])
            self.subentry = SimpleNamespace(data={"price_stale_hours": 24})

    coord_open = _FakeCoord(
        {
            "station_info": {
                "id": 1,
                "name": "Near Open",
                "brand": "Brand A",
                "address": "Via 1",
                "latitude": 41.90,
                "longitude": 12.50,
            },
            "opening_hours": [
                {
                    "giornoSettimanaId": 1,
                    "flagOrarioContinuato": True,
                    "oraAperturaOrarioContinuato": "08:00",
                    "oraChiusuraOrarioContinuato": "20:00",
                }
            ],
            "fuels": {
                "Benzina_self": {
                    "price": 1.80,
                    "is_self": True,
                    "last_update": "2026-06-01T10:00:00+00:00",
                },
                "Benzina_servito": {
                    "price": 2.00,
                    "is_self": False,
                    "last_update": "2026-06-01T10:00:00+00:00",
                },
                "Gasolio_self": {
                    "price": 1.65,
                    "is_self": True,
                    "last_update": "2026-05-01T10:00:00+00:00",
                },
                "Metano_self": {
                    "price": 1.20,
                    "is_self": True,
                    "last_update": "2026-05-01T10:00:00+00:00",
                },
                "Bad_self": {"price": None, "is_self": True},
                "Zero_self": {"price": 0.0, "is_self": True},
                "Negative_self": {"price": -1.0, "is_self": True},
                "Boolean_self": {"price": True, "is_self": True},
                "NaN_self": {"price": float("nan"), "is_self": True},
                "Infinite_self": {"price": float("inf"), "is_self": True},
            },
        }
    )
    coord_closed = _FakeCoord(
        {
            "station_info": {
                "id": "2",
                "name": "Far Closed",
                "brand": "Brand B",
                "address": "Via 2",
                "latitude": 41.91,
                "longitude": 12.5,
            },
            "opening_hours": [{"giornoSettimanaId": 1, "flagChiusura": True}],
            "fuels": {
                "Metano_self": {"price": 1.40, "is_self": True},
                "Benzina_self": {
                    "price": 1.70,
                    "is_self": True,
                    "last_update": "2026-06-01T11:00:00+00:00",
                },
            },
        }
    )
    coord_without_location = _FakeCoord(
        {
            "station_info": {"id": "3", "name": "Station without coordinates"},
            "fuels": {"Benzina_self": {"price": 1.60, "is_self": True}},
        }
    )

    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", _FakeCoord)
    registry = _ServiceRegistry()
    hass = SimpleNamespace(
        services=registry,
        states=SimpleNamespace(get=lambda _z: None),
    )
    _add_hub(hass, e1=coord_open, e2=coord_closed, e3=coord_without_location)
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, SERVICE_COMPARE_STATIONS)]

    with pytest.raises(services_module.ServiceValidationError) as error:
        asyncio.run(handler(SimpleNamespace(data={"sort_by": "distance"})))
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "distance_sort_requires_origin"

    comparison = asyncio.run(
        handler(SimpleNamespace(data={"service_mode": "self", "quantity": 2.5}))
    )
    assert [
        (row["price"], row["unit"], row["estimated_total_eur"], row["savings_eur"])
        for row in comparison["ranking"]
    ] == [
        (1.20, "€/kg", 3.0, 0.5),
        (1.40, "€/kg", 3.5, 0),
        (1.60, "€/L", 4.0, 0.5),
        (1.65, "€/L", 4.12, 0.0),
        (1.70, "€/L", 4.25, 0.25),
        (1.80, "€/L", 4.5, 0),
    ]

    for mode, expected_fuel in (("served", "Benzina_servito"), ("self", "Benzina_self")):
        result = asyncio.run(
            handler(
                SimpleNamespace(
                    data={"service_mode": mode, "only_open": True, "exclude_stale": True}
                )
            )
        )
        assert [
            (row["station_id"], row["fuel_key"], row["service_mode"]) for row in result["ranking"]
        ] == [("1", expected_fuel, mode)]

    distance_call = SimpleNamespace(
        data={
            "fuel_type": "benzina",
            "service_mode": "self",
            "sort_by": "distance",
            "location": {"latitude": 41.9, "longitude": 12.5},
            "quantity": 0,
        }
    )
    row = asyncio.run(
        handler(SimpleNamespace(data={"fuel_type": "Benzina", "station_ids": [" 1 "], "limit": 1}))
    )["ranking"]
    assert len(row) == 1
    assert row[0]["station_id"] == "1"
    assert row[0]["is_open"] is True
    assert (row[0]["latitude"], row[0]["longitude"]) == (41.9, 12.5)
    assert row[0]["last_update"] == "2026-06-01T10:00:00+00:00"
    assert row[0]["price_direction"] == "new"
    assert row[0]["google_maps_url"].endswith("query=41.9,12.5")
    assert row[0]["waze_url"].endswith("ll=41.9,12.5&navigate=yes")

    for latitude, expected in (
        (41.91, [("1", 0.0), ("2", 1.11), ("3", None)]),
        (41.9, [("2", 0.0), ("1", 0.0), ("3", None)]),
    ):
        coord_closed.data["station_info"]["latitude"] = latitude
        ranking = asyncio.run(handler(distance_call))["ranking"]
        assert [(row["station_id"], row.get("distance_km")) for row in ranking] == expected
        assert "distance_km" not in ranking[-1]
        assert all("estimated_total_eur" not in row and "savings_eur" not in row for row in ranking)


@pytest.mark.parametrize(
    ("target", "hub_entry_id", "expected"),
    [
        (
            {
                "device_id": ["dev1", "legacy", "missing_dev"],
                "entity_id": ["sensor.s2", "sensor.missing", "sensor.foreign"],
            },
            None,
            {"101", "202"},
        ),
        ({"device_id": ["hub"]}, None, {"101", "202"}),
        ({"device_id": ["hub"]}, "active_hub", {"101", "202"}),
        ({"entity_id": "none"}, None, set()),
    ],
)
def test_station_services_support_device_and_entity_targets(
    monkeypatch, target, hub_entry_id, expected
) -> None:
    class _RefreshCoord:
        def __init__(self, station_id: str) -> None:
            self.station_id = station_id
            self.subentry = SimpleNamespace(data={})
            self.data = {"station_info": {"id": station_id}, "fuels": {}}
            self.last_update_success = True
            self.last_refresh_from_cache = False
            self.async_request_manual_refresh = AsyncMock()

    c1 = _RefreshCoord("101")
    c2 = _RefreshCoord("202")
    hub_target = _RefreshCoord(HUB_UNIQUE_ID)
    legacy_target = _RefreshCoord("market_summary")
    for coordinator in (c1, c2):
        coordinator.config_entry = SimpleNamespace(entry_id="active_hub")
    for coordinator in (hub_target, legacy_target):
        coordinator.config_entry = SimpleNamespace(entry_id="other_entry")
    devices = {
        "dev1": SimpleNamespace(
            identifiers={(DOMAIN, "101"), (DOMAIN, "market_summary"), ("other", "202")}
        ),
        "hub": SimpleNamespace(
            identifiers={(DOMAIN, HUB_UNIQUE_ID)},
            **(
                {"config_entries": {"active_hub"}}
                if hub_entry_id is None
                else {"config_entry_id": hub_entry_id}
            ),
        ),
        "legacy": SimpleNamespace(identifiers={(DOMAIN, "market_summary")}),
    }
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", _RefreshCoord)

    def resolve_target(_hass, target, *, primary_entities_only=True):
        return SimpleNamespace(
            referenced_devices=set(target.get("device_id", [])),
            referenced=set(target.get("entity_id", [])),
            indirectly_referenced=set(),
        )

    monkeypatch.setattr(services_module, "async_extract_referenced_entity_ids", resolve_target)
    monkeypatch.setattr(
        services_module.dr,
        "async_get",
        lambda _hass: SimpleNamespace(async_get=devices.get),
    )
    entities = {
        "sensor.s2": SimpleNamespace(platform=DOMAIN, config_subentry_id="e2"),
        "sensor.foreign": SimpleNamespace(platform="other", config_subentry_id="legacy"),
    }
    monkeypatch.setattr(
        services_module.er, "async_get", lambda hass: SimpleNamespace(async_get=entities.get)
    )

    registry = _ServiceRegistry()
    hass = SimpleNamespace(
        services=registry,
    )
    _add_hub(hass, e1=c1, e2=c2, hub=hub_target, legacy=legacy_target)
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, services_module.SERVICE_REFRESH_PRICES)]

    call = SimpleNamespace(data=target)
    compare = registry.handlers[(DOMAIN, SERVICE_COMPARE_STATIONS)]
    coordinators = {"e1": c1, "e2": c2, "hub": hub_target, "legacy": legacy_target}
    assert set(asyncio.run(compare(call))["stations"]) == {
        subentry_id
        for subentry_id, coordinator in coordinators.items()
        if coordinator.station_id in expected
    }

    if expected:
        result = asyncio.run(handler(call))
        assert set(result["refreshed_station_ids"]) == expected
    else:
        with pytest.raises(services_module.ServiceValidationError) as error:
            asyncio.run(handler(call))
        assert error.value.translation_key == "no_matching_entries"
    for coordinator in coordinators.values():
        assert coordinator.async_request_manual_refresh.await_count == (
            coordinator.station_id in expected
        )


def test_get_price_history_filters_fuel_and_mode() -> None:
    registry = _ServiceRegistry()
    hass = SimpleNamespace(services=registry)
    coordinator = SimpleNamespace(
        station_id="123",
        data={
            "station_info": {"id": "123"},
            "fuels": {
                "benzina_self": {
                    "price": 1.8,
                    "is_self": True,
                    "price_history": [{"date": "2026-05-31", "price": 1.75}],
                },
                "benzina_servito": {"price": 1.9, "is_self": False, "price_history": []},
                "gasolio_self": {
                    "price": 1.7,
                    "is_self": True,
                    "price_history": [{"date": "2026-05-31", "price": 1.65}],
                },
            },
        },
    )
    _add_hub(hass, entry_1=coordinator)
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, services_module.SERVICE_GET_PRICE_HISTORY)]

    result = asyncio.run(
        handler(SimpleNamespace(data={"fuel_type": "benzina", "service_mode": "self"}))
    )
    assert result["stations"] == {
        "entry_1": {
            "station_id": "123",
            "fuels": {
                "benzina_self": {
                    "price_history": [{"date": "2026-05-31", "price": 1.75}],
                    "service_mode": "self",
                    "unit": "€/L",
                },
            },
        },
    }

    everything = asyncio.run(handler(SimpleNamespace(data={})))
    assert set(everything["stations"]["entry_1"]["fuels"]) == {
        "benzina_self",
        "benzina_servito",
        "gasolio_self",
    }


def test_preview_station_fetches_live_data_with_registry(monkeypatch) -> None:
    registry = _ServiceRegistry()
    hass = SimpleNamespace(services=registry)
    services_module.async_register_services(hass)
    manager = SimpleNamespace(
        is_data_available=lambda _station_id: False,
        async_initialize=AsyncMock(return_value=True),
        get_station_by_id=lambda _station_id: {"name": "Registry"},
    )
    monkeypatch.setattr(services_module, "get_shared_csv_manager", lambda hass: manager)
    calls = []

    async def fake_fetch(hass, station_id, max_wait=None):
        calls.append((station_id, max_wait))
        return {"id": station_id, "name": "Live"}

    monkeypatch.setattr(services_module, "fetch_station_data", fake_fetch)
    handler = registry.handlers[(DOMAIN, services_module.SERVICE_PREVIEW_STATION)]

    result = asyncio.run(handler(SimpleNamespace(data={"station_id": " 123 "})))

    assert result == {"id": "123", "name": "Live", "registry": {"name": "Registry"}}
    assert calls == [("123", services_module.INTERACTIVE_MAX_WAIT_SECONDS)]
    manager.async_initialize.assert_awaited_once_with(station_id="123")


def test_preview_station_translates_api_errors(monkeypatch) -> None:
    import aiohttp

    registry = _ServiceRegistry()
    hass = SimpleNamespace(services=registry)
    services_module.async_register_services(hass)
    monkeypatch.setattr(services_module, "get_shared_csv_manager", lambda hass: SimpleNamespace())
    handler = registry.handlers[(DOMAIN, services_module.SERVICE_PREVIEW_STATION)]

    def fetch_with(status_error):
        async def fetch(hass, station_id, max_wait=None):
            raise status_error

        return fetch

    for status, expectation in (
        (404, services_module.ServiceValidationError),
        (429, services_module.HomeAssistantError),
        (503, services_module.HomeAssistantError),
    ):
        fetch = fetch_with(
            aiohttp.ClientResponseError(Mock(), (), status=status, message="blocked")
        )
        monkeypatch.setattr(services_module, "fetch_station_data", fetch)
        with pytest.raises(expectation) as error:
            asyncio.run(handler(SimpleNamespace(data={"station_id": "123"})))
        if status == 404:
            assert error.value.translation_key == "preview_station_not_found"
        elif status == 429:
            assert error.value.translation_key == "preview_rate_limited"
        else:
            assert error.value.translation_key == "preview_station_unavailable"

    fetch = fetch_with(aiohttp.ClientError("boom"))
    monkeypatch.setattr(services_module, "fetch_station_data", fetch)
    with pytest.raises(services_module.HomeAssistantError) as error:
        asyncio.run(handler(SimpleNamespace(data={"station_id": "123"})))
    assert error.value.translation_key == "preview_station_unavailable"

    with pytest.raises(services_module.ServiceValidationError) as error:
        asyncio.run(handler(SimpleNamespace(data={"station_id": "   "})))
    assert error.value.translation_key == "missing_station_id"


def test_matches_fuel_type_ignores_service_mode_suffix() -> None:
    assert services_module._matches_fuel_type("GPL_self", "self") is False
    assert services_module._matches_fuel_type("GPL_servito", "servito") is False
    assert services_module._matches_fuel_type("GPL_self", "gpl") is True
    assert services_module._matches_fuel_type("GPL_self", "") is True


def test_compare_stations_self_h24_and_deterministic_tie_break(monkeypatch) -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(services_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(price_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(price_module.dt_util, "parse_datetime", datetime.fromisoformat)

    class _Coord:
        def __init__(self, station_id, updated, opening_hours):
            self.station_id = station_id
            self.subentry = SimpleNamespace(data={})
            self.config_entry = SimpleNamespace(options={})
            self.data = {
                "station_info": {
                    "id": station_id,
                    "name": f"St {station_id}",
                    "brand": "Pompe Bianche",
                },
                "opening_hours": opening_hours,
                "fuels": {
                    "Benzina_self": {"price": 1.80, "is_self": True, "last_update": updated},
                    "Benzina_servito": {"price": 1.75, "is_self": False, "last_update": updated},
                },
            }

    older_self_h24 = _Coord(
        "10",
        "2026-06-01T08:00:00+00:00",
        [{"giornoSettimanaId": 1, "flagChiusura": True, "flagSelf": True}],
    )
    newer_open = _Coord(
        "20",
        "2026-06-01T11:00:00+00:00",
        [{"giornoSettimanaId": 1, "flagH24": True}],
    )
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", _Coord)
    registry = _ServiceRegistry()
    hass = SimpleNamespace(services=registry, states=SimpleNamespace(get=lambda _z: None))
    _add_hub(hass, e1=older_self_h24, e2=newer_open)
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, SERVICE_COMPARE_STATIONS)]

    result = asyncio.run(
        handler(
            SimpleNamespace(
                data={"service_mode": "self", "only_open": True, "brands": ["Pompe Bianche"]}
            )
        )
    )
    # Both stations included (10 via self H24, 20 via H24); tied price 1.80 tie-breaks by freshness.
    assert [row["station_id"] for row in result["ranking"]] == ["20", "10"]
