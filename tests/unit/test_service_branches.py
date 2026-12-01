"""Branch tests for service coordinator filtering."""

from __future__ import annotations

import asyncio
from datetime import UTC
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from homeassistant.exceptions import HomeAssistantError

from custom_components.osservaprezzi_carburanti import services as services_module
from custom_components.osservaprezzi_carburanti.const import (
    CSV_REGISTRY_STALE_ISSUE,
    DOMAIN,
    HUB_UNIQUE_ID,
    SERVICE_CLEAR_CACHE,
    SERVICE_COMPARE_STATIONS,
    SERVICE_FORCE_CSV_UPDATE,
    SERVICE_REFRESH_PRICES,
    SERVICE_SEARCH_REGISTRY,
)
from custom_components.osservaprezzi_carburanti.runtime import get_domain_data


class _Coordinator:
    """Small accepted coordinator shape for service handler tests."""

    subentry = SimpleNamespace(data={})
    data = {  # noqa: RUF012
        "station_info": {"id": "123", "name": "Valid station"},
        "fuels": {},
    }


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
        runtime_data=SimpleNamespace(stations=stations),
    )
    hass.config_entries = SimpleNamespace(async_entries=lambda domain: [entry])


def test_maintenance_services_require_admin() -> None:
    registry = _ServiceRegistry()
    hass = SimpleNamespace(services=registry)

    services_module.async_register_services(hass)

    assert registry.admin_services == {
        (DOMAIN, SERVICE_CLEAR_CACHE),
        (DOMAIN, SERVICE_FORCE_CSV_UPDATE),
    }
    assert registry.handlers.keys() - registry.admin_services == {
        (DOMAIN, SERVICE_COMPARE_STATIONS),
        (DOMAIN, SERVICE_REFRESH_PRICES),
        (DOMAIN, SERVICE_SEARCH_REGISTRY),
    }
    assert get_domain_data(hass).services_registered == tuple(
        service for _, service in registry.handlers
    )


def test_compare_stations_skips_coordinators_without_prices(monkeypatch) -> None:
    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", _Coordinator)
    service_registry = _ServiceRegistry()
    hass = SimpleNamespace(
        services=service_registry,
    )

    _add_hub(hass, valid=_Coordinator(), empty=SimpleNamespace(data={}))
    services_module.async_register_services(hass)
    handler = service_registry.handlers[(DOMAIN, SERVICE_COMPARE_STATIONS)]
    result = asyncio.run(handler(SimpleNamespace(data={})))

    assert result["stations"] == {
        "valid": {
            "station_name": "Valid station",
            "station_id": "123",
            "brand": None,
            "address": None,
            "fuels": {},
        }
    }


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
    location = {"latitude": 41.9, "longitude": 12.5, "radius": "unused"}
    assert services_module._validate_location(location) == location
    for data, expected_radius in (
        ({"zone": "zone.home"}, 5.0),
        ({"zone": "zone.home", "location": {"latitude": 0, "longitude": 0, "radius": 500}}, 0.5),
        ({"location": {"latitude": 41.9, "longitude": 12.5}}, 5.0),
        ({"location": {**location, "radius": 200_000}}, 200.0),
        ({"location": {**location, "radius": 500.5}}, 0.5005),
        *(
            ({"location": {**location, "radius": radius}}, 5.0)
            for radius in (True, "500", 0, -1, float("nan"), float("inf"), 200_001, 5e-324)
        ),
    ):
        result = asyncio.run(handler(SimpleNamespace(data=data)))
        assert result["results"][0]["distance_km"] == 0.11
        assert nearby.call_args.kwargs["radius_km"] == expected_radius
    result = asyncio.run(
        handler(SimpleNamespace(data={"location": {**location, "radius": 500}, "radius_km": 0.1}))
    )
    assert result["results"] == []
    assert nearby.call_args.kwargs["radius_km"] == 0.1
    for data in (
        {"zone": "zone.missing"},
        {"location": {"latitude": 41.9}},
        {"location": None},
        {"location": {"latitude": 91, "longitude": 12.5}},
        {"location": {"latitude": 41.9, "longitude": float("nan")}},
        {"zone": "zone.empty"},
    ):
        if data.get("zone") == "zone.empty":
            hass.states.get = lambda zone: SimpleNamespace(attributes={})
        with pytest.raises(services_module.ServiceValidationError) as error:
            asyncio.run(handler(SimpleNamespace(data=data)))
        assert error.value.translation_domain == DOMAIN
        assert error.value.translation_key == (
            "zone_not_found" if data.get("zone") == "zone.missing" else "missing_coordinates"
        )


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected_distance_ranking"),
    [
        *(
            (latitude, longitude, [("1", 0.0), ("2", None)])
            for latitude, longitude in [
                (None, None),
                (True, 12.5),
                (float("nan"), 12.5),
                (91, 12.5),
                (41.9, 181),
            ]
        ),
        (41.91, 12.5, [("1", 0.0), ("2", 1.11)]),
        (41.9, 12.5, [("2", 0.0), ("1", 0.0)]),
    ],
)
def test_compare_stations_ranking_filters_open_distance_and_quantity(
    monkeypatch, latitude, longitude, expected_distance_ranking
) -> None:
    from datetime import datetime

    from custom_components.osservaprezzi_carburanti import price_metadata as price_module

    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(services_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(price_module.dt_util, "now", lambda: now)
    monkeypatch.setattr(price_module.dt_util, "parse_datetime", datetime.fromisoformat)

    class _FakeCoord:
        def __init__(self, data):
            self.data = data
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
                "latitude": latitude,
                "longitude": longitude,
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
    coord_no_hours = _FakeCoord(
        {
            "station_info": {"name": "No Hours"},
            "opening_hours": [],
            "fuels": {},
        }
    )

    monkeypatch.setattr(services_module, "CarburantiDataUpdateCoordinator", _FakeCoord)
    registry = _ServiceRegistry()
    hass = SimpleNamespace(
        services=registry,
        states=SimpleNamespace(get=lambda _z: None),
    )
    _add_hub(hass, e1=coord_open, e2=coord_closed, e3=coord_no_hours)
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, SERVICE_COMPARE_STATIONS)]

    with pytest.raises(services_module.ServiceValidationError) as error:
        asyncio.run(handler(SimpleNamespace(data={"sort_by": "distance"})))
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "distance_sort_requires_origin"

    # Default ranking sorted by price, with cost and savings for the given quantity
    res = asyncio.run(
        handler(
            SimpleNamespace(data={"fuel_type": "benzina", "service_mode": "self", "quantity": 50})
        )
    )
    assert {
        station["station_name"]: station["station_id"] for station in res["stations"].values()
    } == {
        "Near Open": "1",
        "Far Closed": "2",
        "No Hours": None,
    }
    assert [item["station_id"] for item in res["ranking"]] == ["2", "1"]
    assert res["ranking"][0]["estimated_total_eur"] == 85.0
    assert res["ranking"][0]["savings_eur"] == 5.0

    for quantity in (0, 2.5):
        result = asyncio.run(
            handler(SimpleNamespace(data={"service_mode": "self", "quantity": quantity}))
        )
        ranking = result["ranking"]
        assert [(row["price"], row["unit"]) for row in ranking] == [
            (1.20, "€/kg"),
            (1.40, "€/kg"),
            (1.65, "€/L"),
            (1.70, "€/L"),
            (1.80, "€/L"),
        ]
        if quantity:
            assert [row["estimated_total_eur"] for row in ranking] == [3.0, 3.5, 4.12, 4.25, 4.5]
            assert [row["savings_eur"] for row in ranking] == [0.5, 0, 0.38, 0.25, 0]
        else:
            assert all(
                "estimated_total_eur" not in row and "savings_eur" not in row for row in ranking
            )

    empty = asyncio.run(handler(SimpleNamespace(data={"fuel_type": "unknown", "quantity": 10})))
    assert empty["ranking"] == []

    # Served filter + only_open + exclude_stale
    res_served = asyncio.run(
        handler(
            SimpleNamespace(
                data={"service_mode": "served", "only_open": True, "exclude_stale": True}
            )
        )
    )
    assert [item["fuel_key"] for item in res_served["ranking"]] == ["Benzina_servito"]

    assert res_served["ranking"][0]["service_mode"] == "served"
    assert res_served["stations"]["e1"]["fuels"]["Benzina_servito"]["service_mode"] == "served"

    # Exclude stale removes old Gasolio_self
    res_fresh = asyncio.run(
        handler(
            SimpleNamespace(data={"service_mode": "self", "exclude_stale": True, "only_open": True})
        )
    )
    assert [item["fuel_key"] for item in res_fresh["ranking"]] == ["Benzina_self"]

    # Distance ties favor the cheaper price. Missing coordinates sort last.
    res_dist = asyncio.run(
        handler(
            SimpleNamespace(
                data={
                    "fuel_type": "benzina",
                    "service_mode": "self",
                    "sort_by": "distance",
                    "location": {"latitude": 41.9, "longitude": 12.5},
                }
            )
        )
    )
    assert [
        (item["station_id"], item.get("distance_km")) for item in res_dist["ranking"]
    ] == expected_distance_ranking
    if expected_distance_ranking[-1][1] is None:
        assert "distance_km" not in res_dist["ranking"][1]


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
        ({"entity_id": ["sensor.summary"]}, None, {"101", "202"}),
        ({"device_id": ["hub"], "exclude": {"device_id": ["dev1"]}}, None, {"202"}),
        (
            {"entity_id": ["sensor.summary"], "exclude": {"entity_id": ["sensor.s2"]}},
            None,
            {"101"},
        ),
        (
            {"entity_id": "all", "exclude": {"device_id": ["dev1"]}},
            None,
            {"202", HUB_UNIQUE_ID, "market_summary"},
        ),
        (
            {"exclude": {"entity_id": ["sensor.s2"]}},
            None,
            {"101", HUB_UNIQUE_ID, "market_summary"},
        ),
        ({"entity_id": "none"}, None, set()),
    ],
)
def test_station_services_support_device_and_entity_targets(
    monkeypatch, target, hub_entry_id, expected
) -> None:
    class _RefreshCoord(_Coordinator):
        def __init__(self, station_id: str) -> None:
            self.station_id = station_id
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
        if not primary_entities_only:
            assert "exclude" not in target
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
        "sensor.foreign": SimpleNamespace(platform="other", config_subentry_id="e2"),
        "sensor.summary": SimpleNamespace(
            platform=DOMAIN, config_subentry_id=None, config_entry_id="active_hub"
        ),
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
        with pytest.raises(services_module.ServiceValidationError):
            asyncio.run(handler(call))
    for coordinator in coordinators.values():
        assert coordinator.async_request_manual_refresh.await_count == (
            coordinator.station_id in expected
        )


def test_services_ignore_unloaded_and_missing_runtime_entries():
    registry = _ServiceRegistry()
    unloaded = SimpleNamespace(state=object())
    no_runtime = SimpleNamespace(state=services_module.ConfigEntryState.LOADED)
    hass = SimpleNamespace(
        data={},
        services=registry,
        config_entries=SimpleNamespace(async_entries=lambda domain: [unloaded, no_runtime]),
    )
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, SERVICE_COMPARE_STATIONS)]
    assert asyncio.run(handler(SimpleNamespace(data={}))) == {"stations": {}, "ranking": []}


@pytest.mark.parametrize(
    ("service", "operation", "success"),
    [
        (SERVICE_FORCE_CSV_UPDATE, "async_update_csv_data", True),
        (SERVICE_FORCE_CSV_UPDATE, "async_update_csv_data", False),
        (SERVICE_CLEAR_CACHE, "async_initialize", True),
        (SERVICE_CLEAR_CACHE, "async_initialize", False),
        (SERVICE_CLEAR_CACHE, "async_clear_cache", False),
    ],
)
def test_cache_service_clears_stale_issue_after_success(monkeypatch, service, operation, success):
    registry = _ServiceRegistry()
    hass = SimpleNamespace(data={}, services=registry)
    _add_hub(hass)
    manager = SimpleNamespace(
        async_update_csv_data=AsyncMock(return_value=True),
        async_clear_cache=AsyncMock(return_value=True),
        async_initialize=AsyncMock(return_value=True),
    )
    getattr(manager, operation).return_value = success
    monkeypatch.setattr(services_module, "get_shared_csv_manager", lambda hass: manager)
    delete_issue = Mock()
    monkeypatch.setattr(services_module.issue_registry, "async_delete_issue", delete_issue)
    services_module.async_register_services(hass)
    handler = registry.handlers[(DOMAIN, service)]
    if success:
        asyncio.run(handler(SimpleNamespace(data={})))
        delete_issue.assert_called_once_with(hass, DOMAIN, CSV_REGISTRY_STALE_ISSUE)
    else:
        with pytest.raises(HomeAssistantError):
            asyncio.run(handler(SimpleNamespace(data={})))
        delete_issue.assert_not_called()
