"""Tests for config flow validation helpers."""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

sys.path.insert(0, ".")

from custom_components.osservaprezzi_carburanti import api, config_flow
from custom_components.osservaprezzi_carburanti.config_flow import (
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MUNICIPALITY,
    CONF_RADIUS_KM,
    CONF_REFRESH_SCHEDULE,
    CONF_RESULT_LIMIT,
    CONF_STATION_TYPE,
    CONF_TEXT_FILTER,
    CannotConnect,
    InvalidStation,
    OsservaprezziCarburantiConfigFlow,
    RateLimited,
    _validate_station,
)
from custom_components.osservaprezzi_carburanti.const import (
    CONF_CRON_EXPRESSION,
    CONF_MARKET_SUMMARY_FUELS,
    CONF_PRICE_STALE_HOURS,
    CONF_STATION_ID,
    CONF_TRACKED_FUELS,
    CONF_TRACKED_SERVICE_MODES,
)
from custom_components.osservaprezzi_carburanti.csv_manager import (
    RegistrySnapshot,
    RegistryUnavailableError,
)
from custom_components.osservaprezzi_carburanti.discovery import (
    StationCandidate,
)


@pytest.fixture(autouse=True)
def real_local_datetime(monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.dt_util.now",
        lambda: datetime(2026, 10, 18, 12, tzinfo=UTC),
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.dt_util.as_local",
        lambda value: value,
    )


def _make_response_error(status: int) -> aiohttp.ClientResponseError:
    """Create a minimal response error for tests."""
    return aiohttp.ClientResponseError(
        request_info=cast("Any", None),
        history=(),
        status=status,
        message="test",
        headers=cast("Any", None),
    )


def test_validate_station_success(monkeypatch):
    hass_mock = AsyncMock()
    fetch_mock = AsyncMock(return_value={"id": "1234", "name": "Test Station"})
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.fetch_station_data",
        fetch_mock,
    )

    result = asyncio.run(_validate_station(hass_mock, " 1234 "))
    assert result["name"] == "Test Station"
    assert result["payload"] == fetch_mock.return_value
    fetch_mock.assert_awaited_once_with(
        hass_mock, "1234", max_wait=api.INTERACTIVE_MAX_WAIT_SECONDS
    )


def test_validate_station_invalid_payload(monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.fetch_station_data",
        AsyncMock(return_value={"id": "1234"}),
    )

    with pytest.raises(InvalidStation, match="Invalid station data"):
        asyncio.run(_validate_station(AsyncMock(), "1234"))


def test_validate_station_not_found(monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.fetch_station_data",
        AsyncMock(side_effect=_make_response_error(404)),
    )

    try:
        asyncio.run(_validate_station(AsyncMock(), "1234"))
    except InvalidStation:
        pass
    else:
        raise AssertionError("Expected InvalidStation")


def test_validate_station_service_error(monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.fetch_station_data",
        AsyncMock(side_effect=_make_response_error(500)),
    )

    with pytest.raises(CannotConnect, match="Service error: 500"):
        asyncio.run(_validate_station(AsyncMock(), "1234"))


def test_validate_station_rate_limit_has_distinct_error(monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.fetch_station_data",
        AsyncMock(side_effect=_make_response_error(429)),
    )

    with pytest.raises(RateLimited):
        asyncio.run(_validate_station(AsyncMock(), "1234"))


def test_validate_station_connection_error(monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.fetch_station_data",
        AsyncMock(side_effect=aiohttp.ClientError("boom")),
    )

    try:
        asyncio.run(_validate_station(AsyncMock(), "1234"))
    except CannotConnect:
        pass
    else:
        raise AssertionError("Expected CannotConnect")


def test_validate_station_empty_id():
    try:
        asyncio.run(_validate_station(AsyncMock(), "   "))
    except InvalidStation:
        pass
    else:
        raise AssertionError("Expected InvalidStation")


def _make_config_flow(monkeypatch: pytest.MonkeyPatch) -> OsservaprezziCarburantiConfigFlow:
    flow = OsservaprezziCarburantiConfigFlow()
    flow.hass = MagicMock()
    flow.hass.data = {}
    flow.hass.async_add_executor_job = AsyncMock(
        side_effect=lambda function, *args: function(*args)
    )
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(
        side_effect=lambda **kwargs: {"type": "create_entry", **kwargs}
    )
    flow.async_show_form = MagicMock(side_effect=lambda **kwargs: {"type": "form", **kwargs})
    return flow


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (InvalidStation("bad"), "invalid_station"),
        (CannotConnect("down"), "cannot_connect"),
        (ValueError("unexpected"), "unknown"),
    ],
)
def test_config_flow_user_errors_show_form(
    monkeypatch: pytest.MonkeyPatch,
    side_effect: Exception,
    error: str,
) -> None:
    flow = _make_config_flow(monkeypatch)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        AsyncMock(side_effect=side_effect),
    )

    result = asyncio.run(flow.async_step_user({CONF_STATION_ID: "123"}))

    assert result["type"] == "form"
    assert result["step_id"] == "station_id"
    assert result["errors"] == {CONF_STATION_ID: error}


def _candidate(station_id: str = "123", *, name: str = "Station") -> StationCandidate:
    return StationCandidate(
        station_id=station_id,
        name=name,
        brand="Brand",
        address="Via Roma 1",
        municipality="Roma",
        province="RM",
        station_type="Stradale",
        distance_km=1.25,
    )


def test_config_flow_validates_and_adds_duplicate_selection_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate(),)
    validate_mock = AsyncMock(return_value={"name": "Station"})
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        validate_mock,
    )

    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123", "123"]}))

    assert result["type"] == "create_entry"
    assert result["subentries"] == [
        {
            "data": {CONF_STATION_ID: "123"},
            "subentry_type": "station",
            "title": "Station",
            "unique_id": "123",
        }
    ]
    validate_mock.assert_awaited_once_with(flow.hass, "123")


@pytest.mark.parametrize(
    ("updated_at", "formatted"),
    [(datetime(2026, 7, 27, tzinfo=UTC), "2026-07-27 00:00 UTC"), (None, "—")],
)
def test_config_flow_home_uses_stale_registry_notice(
    monkeypatch: pytest.MonkeyPatch, updated_at: datetime | None, formatted: str
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = 41.9
    flow.hass.config.longitude = 12.5
    manager = MagicMock()
    manager.registry_station_types = MagicMock(return_value=())
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(
                {
                    "id": "123",
                    "name": "Station",
                    "latitude": 41.91,
                    "longitude": 12.5,
                },
            ),
            updated_at=updated_at,
            is_stale=True,
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 5}))

    assert result["step_id"] == "select_station"
    assert result["description_placeholders"]["registry_updated"] == formatted


def test_config_flow_home_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = None
    flow.hass.config.longitude = None

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 5}))

    assert result["errors"] == {"base": "home_location_unavailable"}

    flow.hass.config.latitude = 41.9
    flow.hass.config.longitude = 12.5
    manager = MagicMock()
    manager.registry_station_types = MagicMock(return_value=())
    manager.async_ensure_registry = AsyncMock(side_effect=RegistryUnavailableError("unavailable"))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 5}))

    assert result["errors"] == {"base": "registry_unavailable"}


def test_candidate_label_contains_distance_location_and_id() -> None:
    label = OsservaprezziCarburantiConfigFlow._format_candidate_label(_candidate())

    assert label == "1.2 km · Station · Brand · Stradale · Via Roma 1, Roma, RM · ID 123"


def test_candidate_label_without_distance_uses_area_and_avoids_duplicate_brand() -> None:
    candidate = StationCandidate(
        station_id="456",
        name="Brand Roma",
        brand="Brand",
        address=None,
        municipality="Roma",
        province="RM",
        station_type=None,
    )

    label = OsservaprezziCarburantiConfigFlow._format_candidate_label(candidate)

    assert label == "Brand Roma · Roma, RM · ID 456"


def test_candidate_label_preserves_brand_type_and_address() -> None:
    candidate = StationCandidate(
        station_id="987654",
        name="Stazione di servizio con un nome molto lungo",
        brand="Un marchio altrettanto lungo",
        address="Via con un indirizzo molto lungo 123456789",
        municipality="Roma",
        province="RM",
        station_type="Stradale",
        distance_km=1.25,
    )

    label = OsservaprezziCarburantiConfigFlow._format_candidate_label(candidate)

    assert "Via con un indirizzo" in label
    assert "Un marchio altrettanto lungo · Stradale" in label
    assert label.endswith(" · ID 987654")


def test_config_flow_coordinates_search_with_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    station = {
        "id": "123",
        "name": "Stazione Città",
        "station_type": "Autostradale",
        "latitude": 41.9,
        "longitude": 12.5,
    }
    manager = SimpleNamespace(
        registry_station_types=lambda: ("Stradale", "Autostradale"),
        async_ensure_registry=AsyncMock(
            return_value=RegistrySnapshot(
                stations=(
                    station,
                    {**station, "id": "456", "station_type": "Stradale"},
                    {**station, "id": "789", "name": "Stazione Villaggio"},
                ),
                updated_at=None,
                is_stale=False,
            )
        ),
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(
        flow.async_step_coordinates(
            {
                "location": {CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5, "radius": 3500},
                CONF_TEXT_FILTER: "citta",
                CONF_STATION_TYPE: "Autostradale",
            }
        )
    )

    assert result["step_id"] == "select_station"
    assert [candidate.station_id for candidate in flow._nearby_candidates] == ["123"]
    search = flow.hass.async_add_executor_job.await_args.args[0]
    assert search.keywords["radius_km"] == 3.5


def test_config_flow_coordinates_rejects_invalid_radius(monkeypatch):
    flow = _make_config_flow(monkeypatch)

    result = asyncio.run(
        flow.async_step_coordinates(
            {"location": {CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5, "radius": float("nan")}}
        )
    )

    assert result["errors"] == {"base": "invalid_radius"}
    flow.hass.async_add_executor_job.assert_not_awaited()


def test_config_flow_area_reports_registry_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = SimpleNamespace(
        registry_station_types=lambda: (),
        registry_provinces=lambda: (),
        async_ensure_registry=AsyncMock(side_effect=RegistryUnavailableError("offline")),
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_area({CONF_MUNICIPALITY: "Roma"}))
    assert result["errors"] == {"base": "registry_unavailable"}


def test_home_search_retains_values_after_failure(monkeypatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = None
    flow.hass.config.longitude = None
    manager = SimpleNamespace(registry_station_types=lambda: ())
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, values: schema)
    values = {CONF_RADIUS_KM: 17, CONF_TEXT_FILTER: "Eni", CONF_RESULT_LIMIT: 9}
    result = asyncio.run(flow.async_step_home(values))
    assert result["errors"] == {"base": "home_location_unavailable"}
    assert flow.add_suggested_values_to_schema.call_args.args[1] == values
    asyncio.run(flow.async_step_home())
    assert flow.add_suggested_values_to_schema.call_args.args[1] == values


def test_failed_batch_selection_retains_choices_without_creating_hub(monkeypatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"), _candidate("456", name="Second station"))
    validate = AsyncMock(side_effect=[{"name": "First"}, CannotConnect("offline")])
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station", validate
    )
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, values: schema)
    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123", "456"]}))
    assert result["errors"] == {"base": "station_validation_failed"}
    assert result["description_placeholders"]["failed_station"] == "Second station"
    assert result["description_placeholders"]["failed_station_id"] == "456"
    assert flow.add_suggested_values_to_schema.call_args.args[1] == {
        CONF_STATION_ID: ["123", "456"]
    }
    flow.async_create_entry.assert_not_called()


def test_long_label_without_address_keeps_distance_and_id() -> None:
    candidate = StationCandidate("123", "Station " * 20, None, None, None, None, None, 12.5)
    label = OsservaprezziCarburantiConfigFlow._format_candidate_label(candidate)
    assert label.startswith("12 km · ")
    assert label.endswith(" · ID 123")


def test_stale_selection_of_only_configured_station_is_rejected(monkeypatch) -> None:
    """Handle a stale client selection while other stations remain addable."""
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"), _candidate("456"))
    flow._configured_station_ids = MagicMock(return_value={"123"})
    validate = AsyncMock()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station", validate
    )
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, values: schema)
    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123"]}))
    assert result["errors"] == {"base": "already_configured"}
    assert flow.add_suggested_values_to_schema.call_args.args[1] == {CONF_STATION_ID: []}
    validate.assert_not_awaited()


def test_station_type_selector_uses_cache_suggestions_without_loading_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = MagicMock()
    manager.registry_station_types = MagicMock(return_value=("Stradale", "Autostradale"))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home())

    assert result["type"] == "form"
    manager.registry_station_types.assert_called_once_with()
    manager.async_ensure_registry.assert_not_called()


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        (InvalidStation("missing"), "invalid_station"),
        (RateLimited("wait"), "rate_limited"),
    ],
)
def test_single_selected_station_validation_error(monkeypatch, exception, error):
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate(),)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        AsyncMock(side_effect=exception),
    )
    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123"]}))
    assert result["errors"] == {"base": error}
    assert bool(flow._nearby_candidates) is not isinstance(exception, InvalidStation)


def test_zone_search_and_invalid_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.states.get.return_value = None
    assert asyncio.run(flow.async_step_zone({"zone": "zone.missing"}))["errors"] == {
        "base": "invalid_location"
    }
    flow.hass.states.get.return_value = MagicMock(attributes={"latitude": 41.9, "longitude": 12.5})
    flow._async_search_nearby = AsyncMock(return_value=({"type": "form"}, None))
    assert (
        asyncio.run(flow.async_step_zone({"zone": "zone.home", "radius_km": 5}))["type"] == "form"
    )
    flow._async_search_nearby = AsyncMock(return_value=(None, "no_stations_found"))
    assert asyncio.run(flow.async_step_zone({"zone": "zone.home", "radius_km": 5}))["errors"] == {
        "base": "no_stations_found"
    }
    assert asyncio.run(flow.async_step_zone())["step_id"] == "zone"


def _make_station_flow(monkeypatch):
    from custom_components.osservaprezzi_carburanti.config_flow import StationSubentryFlow

    flow = StationSubentryFlow()
    flow.context = {"source": "user"}
    station = MagicMock(
        subentry_id="sub", unique_id="123", subentry_type="station", data={CONF_STATION_ID: "123"}
    )
    entry = MagicMock(subentries={"sub": station}, options={}, runtime_data=None)
    flow.hass = MagicMock()
    flow._get_entry = MagicMock(return_value=entry)
    flow._get_reconfigure_subentry = MagicMock(return_value=station)
    flow.async_show_form = MagicMock(side_effect=lambda **kwargs: {"type": "form", **kwargs})
    flow.async_abort = MagicMock(side_effect=lambda **kwargs: {"type": "abort", **kwargs})
    flow.async_update_and_abort = MagicMock(
        side_effect=lambda *args, **kwargs: {"type": "abort", **kwargs}
    )
    return flow, entry, station


def test_station_subentry_rejects_duplicate_without_validation(monkeypatch):
    flow, _, _ = _make_station_flow(monkeypatch)
    validate = AsyncMock()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station", validate
    )
    assert (
        asyncio.run(flow.async_step_station_id({CONF_STATION_ID: "123"}))["reason"]
        == "already_configured"
    )
    validate.assert_not_awaited()


def test_station_settings_save_padded_custom_cron(monkeypatch):
    flow, _entry, _station = _make_station_flow(monkeypatch)
    values = {
        CONF_REFRESH_SCHEDULE: "custom",
        CONF_PRICE_STALE_HOURS: "48",
        CONF_TRACKED_FUELS: ["HVO"],
        CONF_TRACKED_SERVICE_MODES: ["servito", "self"],
    }
    assert asyncio.run(flow.async_step_station_settings(values))["step_id"] == "custom_cron"
    result = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: " 0 6 * * * "}))
    assert result["data"] == {
        CONF_STATION_ID: "123",
        CONF_CRON_EXPRESSION: "0 6 * * *",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_FUELS: ["HVO"],
        CONF_TRACKED_SERVICE_MODES: ["served", "self"],
    }
    flow.async_update_and_abort.assert_called_once()
    assert flow.async_update_and_abort.call_args.kwargs["data"] == {
        CONF_STATION_ID: "123",
        CONF_CRON_EXPRESSION: "0 6 * * *",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_FUELS: ["HVO"],
        CONF_TRACKED_SERVICE_MODES: ["served", "self"],
    }


@pytest.mark.parametrize(
    ("schedule", "cron"),
    [
        ("daily", "30 8 * * *"),
        ("twice_daily", "30 7,19 * * *"),
        ("weekdays", "0 8 * * 1-5"),
    ],
)
def test_station_settings_save_preset(monkeypatch, schedule, cron):
    flow, _, _ = _make_station_flow(monkeypatch)
    result = asyncio.run(
        flow.async_step_station_settings(
            {
                CONF_REFRESH_SCHEDULE: schedule,
                CONF_PRICE_STALE_HOURS: "168",
            }
        )
    )
    expected = {CONF_STATION_ID: "123"}
    if schedule != "daily":
        expected[CONF_CRON_EXPRESSION] = cron
    assert result["data"] == expected


def test_station_settings_store_only_hub_overrides(monkeypatch):
    flow, entry, station = _make_station_flow(monkeypatch)
    entry.options = {
        CONF_CRON_EXPRESSION: "0 6 * * *",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_FUELS: ["Benzina", "Gasolio"],
        CONF_TRACKED_SERVICE_MODES: ["self", "served"],
    }
    station.data.update({CONF_PRICE_STALE_HOURS: 24, "metadata": "preserved"})
    form = asyncio.run(
        flow.async_step_station_settings(
            {
                CONF_REFRESH_SCHEDULE: "custom",
                CONF_PRICE_STALE_HOURS: "48",
                CONF_TRACKED_FUELS: [" gasolio ", "benzina"],
                CONF_TRACKED_SERVICE_MODES: ["served", "self"],
            }
        )
    )
    assert form["step_id"] == "custom_cron"
    result = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: "0 6 * * *"}))
    assert result["data"] == {CONF_STATION_ID: "123", "metadata": "preserved"}


def test_station_fuel_options(monkeypatch):
    flow, entry, _ = _make_station_flow(monkeypatch)
    coordinator = SimpleNamespace(data={"fuels": {"hvo_servito": {}, "hvo_self": {}}})
    entry.runtime_data = SimpleNamespace(stations={"sub": SimpleNamespace(coordinator=coordinator)})
    assert flow._fuel_options(["benzina", "Premium", "BENZINA"]) == [
        "benzina",
        "Premium",
        "Gasolio",
        "GPL",
        "Metano",
        "HVO",
    ]


def test_station_selection_rechecks_duplicates(monkeypatch):
    flow, _, _ = _make_station_flow(monkeypatch)
    result = asyncio.run(
        flow._async_create_selected_stations(["123"], {"123": {"name": "Station"}})
    )
    assert result == {"type": "abort", "reason": "already_configured"}


def test_station_settings_show_placeholder_for_invalid_stored_cron(monkeypatch):
    flow, _, station = _make_station_flow(monkeypatch)
    station.data[CONF_CRON_EXPRESSION] = "invalid"
    next_run = MagicMock(side_effect=config_flow.CronSimError)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_next_run_time",
        next_run,
    )
    result = asyncio.run(flow.async_step_station_settings())
    assert result["description_placeholders"] == {"next_run": "—"}
    next_run.assert_called_once_with("invalid")


def test_hub_market_summary_options_include_saved_and_reported_fuels(monkeypatch):
    selector = MagicMock()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.SelectSelector", selector
    )
    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    station = SimpleNamespace(
        coordinator=SimpleNamespace(
            data={"fuels": {"blue_diesel_self": {}, "gnl_servito": {}, "HVO_self": {}}}
        )
    )
    flow.config_entry = MagicMock(
        options={"market_summary_fuels": ["HVO", "Gasolio Speciale"]},
        runtime_data=SimpleNamespace(stations={"station": station}),
    )
    asyncio.run(flow.async_step_init())
    selector.assert_any_call(
        {
            "options": [
                "HVO",
                "Gasolio Speciale",
                "Benzina",
                "Gasolio",
                "GPL",
                "Metano",
                "Blue Diesel",
                "GNL",
            ],
            "multiple": True,
            "custom_value": True,
        }
    )


def test_hub_options_custom_schedule_preserves_settings():
    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    existing_options = {CONF_TRACKED_FUELS: ["HVO"], "legacy": "preserved"}
    flow.config_entry = SimpleNamespace(options=existing_options, runtime_data=None)
    custom_form = asyncio.run(
        flow.async_step_init(
            {
                CONF_REFRESH_SCHEDULE: "custom",
                CONF_PRICE_STALE_HOURS: "48",
                CONF_TRACKED_SERVICE_MODES: ["servito", "SELF"],
                CONF_MARKET_SUMMARY_FUELS: [" Metano ", "metano!", "---", "   "],
            }
        )
    )
    assert custom_form["step_id"] == "custom_cron"
    invalid = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: "noon"}))
    assert invalid["errors"] == {CONF_CRON_EXPRESSION: "invalid_cron_expression"}
    assert flow.config_entry.options == {CONF_TRACKED_FUELS: ["HVO"], "legacy": "preserved"}
    valid = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: " 0 6 * * 1-5 "}))
    assert valid["data"] == {
        **existing_options,
        CONF_CRON_EXPRESSION: "0 6 * * 1-5",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_SERVICE_MODES: ["served", "self"],
        CONF_MARKET_SUMMARY_FUELS: ["Metano"],
    }


def test_hub_options_offer_reported_and_saved_fuels(monkeypatch):
    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    stations = {
        "station": SimpleNamespace(
            coordinator=SimpleNamespace(data={"fuels": {"HVO_servito": {}, "diesel+_self": {}}})
        )
    }
    flow.config_entry = MagicMock(
        options={CONF_TRACKED_FUELS: ["hvo", "Premium", "premium"]},
        runtime_data=MagicMock(stations=stations),
    )
    selector_config = MagicMock(side_effect=lambda **kwargs: kwargs)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.SelectSelectorConfig",
        selector_config,
    )

    asyncio.run(flow.async_step_init())

    assert selector_config.call_args_list[2].kwargs["options"] == [
        "hvo",
        "Premium",
        "Benzina",
        "Gasolio",
        "GPL",
        "Metano",
        "Diesel+",
    ]


def test_normalize_station_id_and_section_fallback(monkeypatch):
    from custom_components.osservaprezzi_carburanti import config_flow

    assert (
        config_flow._normalize_station_id(
            " https://carburanti.mise.gov.it/ospzSearch/dettaglio/54233/ "
        )
        == "54233"
    )
    assert (
        config_flow._normalize_station_id(
            "http://carburanti.mimit.gov.it/ospzSearch/dettaglio/12345"
        )
        == "12345"
    )
    for bad_url in (
        "https://example.com/ospzSearch/dettaglio/12345",
        "https://carburanti.mise.gov.it/other/12345",
        "ftp://carburanti.mise.gov.it/ospzSearch/dettaglio/12345",
        "http://[::1",
    ):
        with pytest.raises(config_flow.InvalidStation):
            config_flow._normalize_station_id(bad_url)

    monkeypatch.setattr(config_flow.data_entry_flow, "section", None, raising=False)
    raw_fields = {"a": str}
    assert config_flow._section_fields("advanced_filters", raw_fields) is raw_fields


def test_custom_cron_form_rejects_too_frequent_and_handles_invalid_default():
    from custom_components.osservaprezzi_carburanti import config_flow

    saved, errors, placeholders = config_flow._custom_cron_form(
        "0 8 * * *", {CONF_CRON_EXPRESSION: "*/5 * * * *"}
    )
    assert saved is None
    assert errors == {CONF_CRON_EXPRESSION: "cron_too_frequent"}
    assert placeholders["next_runs"] != "—"

    # Invalid stored cron with no user submission shows placeholder without error.
    saved, errors, placeholders = config_flow._custom_cron_form("not-a-cron", None)
    assert saved is None
    assert errors == {}
    assert placeholders == {"next_runs": "—"}


def test_confirm_stations_and_multi_station_id_input(monkeypatch):
    from custom_components.osservaprezzi_carburanti import config_flow

    flow = OsservaprezziCarburantiConfigFlow()
    flow.hass = MagicMock()
    flow.async_show_form = MagicMock(side_effect=lambda **kwargs: kwargs)
    flow._pending_stations = {
        "10": {
            "name": "Station Ten",
            "payload": {"fuels": [{"name": "Benzina"}, {"name": "Gasolio"}]},
        }
    }
    flow._confirm_return_step = "select_station"
    form = asyncio.run(flow.async_step_confirm_stations())
    assert form["step_id"] == "confirm_stations"
    assert (
        "Station Ten (ID 10) — Benzina, Gasolio"
        in form["description_placeholders"]["station_fuels"]
    )

    flow._async_step_select_station = AsyncMock(return_value={"step_id": "select_station"})
    assert asyncio.run(
        flow.async_step_confirm_stations({config_flow.CONF_REFINE_SEARCH: True})
    ) == {"step_id": "select_station"}

    flow._confirm_return_step = "station_id"
    flow.async_step_station_id = AsyncMock(return_value={"step_id": "station_id"})
    assert asyncio.run(
        flow.async_step_confirm_stations({config_flow.CONF_REFINE_SEARCH: True})
    ) == {"step_id": "station_id"}

    # Multi-ID input validates and creates multiple stations, or aborts if already configured.
    multi_flow = OsservaprezziCarburantiConfigFlow()
    multi_flow.hass = MagicMock()
    multi_flow.async_abort = MagicMock(side_effect=lambda **kwargs: kwargs)
    multi_flow._configured_station_ids = MagicMock(return_value={"99"})
    assert (
        asyncio.run(multi_flow._handle_station_input({CONF_STATION_ID: "99, 100"}, "station_id"))[
            "reason"
        ]
        == "already_configured"
    )

    multi_flow._configured_station_ids = MagicMock(return_value=set())
    monkeypatch.setattr(
        config_flow,
        "_validate_station",
        AsyncMock(side_effect=lambda _hass, sid: {"name": f"Station {sid}"}),
    )
    multi_flow._async_create_selected_stations = AsyncMock(return_value={"type": "create_entry"})
    assert asyncio.run(
        multi_flow._handle_station_input({CONF_STATION_ID: "10, 20"}, "station_id")
    ) == {"type": "create_entry"}
    multi_flow._async_create_selected_stations.assert_awaited_once()


def test_options_flow_validation_errors_and_search_bounds(monkeypatch):
    from custom_components.osservaprezzi_carburanti import config_flow
    from custom_components.osservaprezzi_carburanti.const import CONF_CUSTOM_HOLIDAYS

    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    flow.config_entry = MagicMock(options={}, runtime_data=None)
    result = asyncio.run(
        flow.async_step_init(
            {
                CONF_REFRESH_SCHEDULE: "bogus",
                CONF_PRICE_STALE_HOURS: "bad",
                CONF_CUSTOM_HOLIDAYS: "not-a-date",
            }
        )
    )
    assert result["errors"] == {
        CONF_PRICE_STALE_HOURS: "invalid_stale_hours",
        CONF_REFRESH_SCHEDULE: "invalid_schedule",
        CONF_CUSTOM_HOLIDAYS: "invalid_custom_holidays",
    }

    with pytest.raises(ValueError, match="Result limit"):
        OsservaprezziCarburantiConfigFlow._search_filters(
            {config_flow.CONF_RESULT_LIMIT: config_flow.MAX_RESULT_LIMIT + 1}
        )

    nearby_flow = OsservaprezziCarburantiConfigFlow()
    nearby_flow.hass = MagicMock()
    res, err = asyncio.run(
        nearby_flow._async_search_nearby(
            latitude=41.9,
            longitude=12.5,
            user_input={config_flow.CONF_RADIUS_KM: config_flow.MAX_RADIUS_KM + 1},
            source_step="coordinates",
        )
    )
    assert res is None
    assert err == "unknown"

    manager = MagicMock(async_update_csv_data=AsyncMock(return_value=False))
    monkeypatch.setattr(config_flow, "get_shared_csv_manager", lambda _hass: manager)
    with pytest.raises(config_flow.RegistryUnavailableError):
        asyncio.run(nearby_flow._async_search_registry({config_flow.CONF_REFRESH_REGISTRY: True}))
