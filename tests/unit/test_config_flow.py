"""Tests for config flow validation helpers."""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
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
    CONF_PROVINCE,
    CONF_RADIUS_KM,
    CONF_REFRESH_SCHEDULE,
    CONF_RESULT_LIMIT,
    CONF_STATION_TYPE,
    CONF_TEXT_FILTER,
    DEFAULT_RADIUS_KM,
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
        request_info=cast(Any, None),
        history=(),
        status=status,
        message="test",
        headers=cast(Any, None),
    )


def test_validate_station_success(monkeypatch):
    hass_mock = AsyncMock()
    fetch_mock = AsyncMock(return_value={"id": "1234", "name": "Test Station"})
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.fetch_station_data",
        fetch_mock,
    )

    result = asyncio.run(_validate_station(hass_mock, " 1234 "))
    assert result == {"name": "Test Station"}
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


def test_validate_station_fast_fails_during_shared_backoff(monkeypatch):
    hass = SimpleNamespace(data={})
    session = MagicMock()
    sleep = AsyncMock(side_effect=AssertionError("Config flow waited for the backoff"))
    monkeypatch.setattr(api, "async_get_clientsession", lambda _: session)
    monkeypatch.setattr(api.asyncio, "sleep", sleep)

    async def validate():
        await api._apply_rate_limit_backoff(hass, 300)
        with pytest.raises(RateLimited, match="Service rate limit exceeded"):
            await _validate_station(hass, "1234")

    asyncio.run(validate())
    sleep.assert_not_awaited()
    session.get.assert_not_called()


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
    flow.hass.config_entries.flow.async_init = AsyncMock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(
        side_effect=lambda **kwargs: {"type": "create_entry", **kwargs}
    )
    flow.async_show_form = MagicMock(side_effect=lambda **kwargs: {"type": "form", **kwargs})
    flow.async_show_menu = MagicMock(side_effect=lambda **kwargs: {"type": "menu", **kwargs})
    flow.async_abort = MagicMock(side_effect=lambda **kwargs: {"type": "abort", **kwargs})
    flow._get_reconfigure_entry = MagicMock()
    flow._async_current_entries = MagicMock(return_value=[])
    flow._configured_station_ids = lambda: {
        str(item.data[CONF_STATION_ID]) for item in flow._async_current_entries()
    }
    flow.async_update_reload_and_abort = MagicMock(
        side_effect=lambda entry, **kwargs: {
            "type": "abort",
            "reason": "reconfigure_successful",
            "entry": entry,
            **kwargs,
        }
    )
    return flow


def test_config_flow_user_success(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _make_config_flow(monkeypatch)
    validate_mock = AsyncMock(return_value={"name": "Station"})
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        validate_mock,
    )

    result = asyncio.run(flow.async_step_user({CONF_STATION_ID: " 123 "}))

    assert result == {
        "type": "create_entry",
        "title": "Osservaprezzi Carburanti",
        "data": {},
        "subentries": [
            {
                "data": {CONF_STATION_ID: "123"},
                "subentry_type": "station",
                "title": "Station",
                "unique_id": "123",
            }
        ],
    }
    assert flow.async_set_unique_id.await_args.args == ("hub",)
    assert flow._abort_if_unique_id_configured.call_count == 2
    validate_mock.assert_awaited_once_with(flow.hass, "123")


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


def test_config_flow_user_initial_form(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _make_config_flow(monkeypatch)

    result = asyncio.run(flow.async_step_user())

    assert result["type"] == "menu"
    assert result["step_id"] == "user"
    assert result["menu_options"] == [
        "home",
        "coordinates",
        "zone",
        "area",
        "station_id",
    ]


def _candidate(station_id: str = "123") -> StationCandidate:
    return StationCandidate(
        station_id=station_id,
        name="Station",
        brand="Brand",
        address="Via Roma 1",
        municipality="Roma",
        province="RM",
        station_type="Stradale",
        distance_km=1.25,
    )


def test_config_flow_manual_id_step(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _make_config_flow(monkeypatch)

    result = asyncio.run(flow.async_step_station_id())

    assert result["type"] == "form"
    assert result["step_id"] == "station_id"
    assert result["errors"] == {}


def test_config_flow_home_search_and_selection(monkeypatch: pytest.MonkeyPatch) -> None:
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
                    "brand": "Brand",
                    "address": "Via Roma 1",
                    "latitude": 41.91,
                    "longitude": 12.5,
                },
            ),
            updated_at=datetime(2026, 7, 28, tzinfo=UTC),
            is_stale=False,
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 5}))

    assert result["type"] == "form"
    assert result["step_id"] == "select_station"
    assert result["errors"] == {}
    manager.async_ensure_registry.assert_awaited_once_with(allow_stale=True)

    validate_mock = AsyncMock(return_value={"name": "Station"})
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        validate_mock,
    )
    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: "123"}))

    assert result == {
        "type": "create_entry",
        "title": "Osservaprezzi Carburanti",
        "data": {},
        "subentries": [
            {
                "data": {CONF_STATION_ID: "123"},
                "subentry_type": "station",
                "title": "Station",
                "unique_id": "123",
            }
        ],
    }
    validate_mock.assert_awaited_once_with(flow.hass, "123")


def test_config_flow_adds_multiple_selected_stations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"), _candidate("456"))
    flow._registry_updated = "2026-08-28"
    validate_mock = AsyncMock(side_effect=[{"name": "First"}, {"name": "Second"}])
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        validate_mock,
    )

    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123", "123", "456"]}))

    assert result == {
        "type": "create_entry",
        "title": "Osservaprezzi Carburanti",
        "data": {},
        "subentries": [
            {
                "data": {CONF_STATION_ID: "123"},
                "subentry_type": "station",
                "title": "First",
                "unique_id": "123",
            },
            {
                "data": {CONF_STATION_ID: "456"},
                "subentry_type": "station",
                "title": "Second",
                "unique_id": "456",
            },
        ],
    }
    flow.hass.config_entries.flow.async_init.assert_not_awaited()
    assert validate_mock.await_args_list == [
        ((flow.hass, "123"),),
        ((flow.hass, "456"),),
    ]


def test_config_flow_skips_already_configured_batch_station(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"), _candidate("456"))
    flow._registry_updated = "2026-08-28"
    flow._async_current_entries.return_value = [MagicMock(data={CONF_STATION_ID: "456"})]
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        AsyncMock(return_value={"name": "New Station"}),
    )

    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123", "456"]}))

    assert result == {
        "type": "create_entry",
        "title": "Osservaprezzi Carburanti",
        "data": {},
        "subentries": [
            {
                "data": {CONF_STATION_ID: "123"},
                "subentry_type": "station",
                "title": "New Station",
                "unique_id": "123",
            }
        ],
    }
    flow.hass.config_entries.flow.async_init.assert_not_awaited()


def test_config_flow_rejects_batch_when_all_stations_are_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"), _candidate("456"))
    flow._async_current_entries.return_value = [
        MagicMock(data={CONF_STATION_ID: "123"}),
        MagicMock(data={CONF_STATION_ID: "456"}),
    ]

    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123", "456"]}))

    assert result["errors"] == {"base": "all_stations_configured"}


def test_config_flow_home_uses_stale_registry_notice(
    monkeypatch: pytest.MonkeyPatch,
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
            updated_at=datetime(2026, 7, 27, tzinfo=UTC),
            is_stale=True,
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 5}))

    assert result["step_id"] == "select_station"
    assert result["description_placeholders"] == {
        "registry_updated": "2026-07-27 00:00 UTC",
        "result_count": "1",
        "configured_count": "0",
        "result_limit": "20",
        "failed_station": "",
        "failed_station_id": "",
    }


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


def test_config_flow_home_no_results(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = 41.9
    flow.hass.config.longitude = 12.5
    manager = MagicMock()
    manager.registry_station_types = MagicMock(return_value=())
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=(),
            updated_at=None,
            is_stale=False,
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 5}))

    assert result["errors"] == {"base": "no_stations_found"}


def test_config_flow_home_accepts_custom_radius_and_result_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = 41.9
    flow.hass.config.longitude = 12.5
    manager = _registry_manager(
        (
            {
                "id": "123",
                "name": "Station",
                "latitude": 41.91,
                "longitude": 12.5,
            },
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 3.5, CONF_RESULT_LIMIT: 7}))

    assert result["step_id"] == "select_station"


def test_config_flow_limits_area_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = _registry_manager(
        (
            {"id": "123", "name": "Alpha", "municipality": "Roma"},
            {"id": "456", "name": "Beta", "municipality": "Roma"},
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_area({CONF_MUNICIPALITY: "Roma", CONF_RESULT_LIMIT: 1}))

    assert result["step_id"] == "select_station"
    assert result["description_placeholders"]["result_limit"] == "1"
    assert len(flow._nearby_candidates) == 1


def test_config_flow_home_formats_missing_registry_timestamp(
    monkeypatch: pytest.MonkeyPatch,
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
            updated_at=None,
            is_stale=True,
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_home({CONF_RADIUS_KM: 5}))

    assert result["description_placeholders"] == {
        "registry_updated": "—",
        "result_count": "1",
        "configured_count": "0",
        "result_limit": "20",
        "failed_station": "",
        "failed_station_id": "",
    }


def test_config_flow_rejects_selection_outside_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate(),)
    flow._registry_updated = "2026-07-28"

    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: "not-in-results"}))

    assert result["type"] == "form"
    assert result["errors"] == {"base": "invalid_station"}


def test_config_flow_select_without_results_returns_to_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)

    result = asyncio.run(flow.async_step_select_station())

    assert result["step_id"] == "home"


def test_config_flow_stale_selection_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate(),)
    flow._registry_updated = "2026-07-27"

    result = asyncio.run(flow.async_step_select_station())

    assert result["step_id"] == "select_station"


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        (CannotConnect("down"), "cannot_connect"),
        (ValueError("unexpected"), "unknown"),
    ],
)
def test_config_flow_nearby_selection_errors(
    monkeypatch: pytest.MonkeyPatch,
    side_effect: Exception,
    expected_error: str,
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate(),)
    flow._registry_updated = "2026-07-28"
    monkeypatch.setattr(
        flow,
        "_async_create_selected_stations",
        AsyncMock(side_effect=side_effect),
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        AsyncMock(return_value={"name": "Station"}),
    )

    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: "123"}))

    assert result["errors"] == {"base": expected_error}


def test_candidate_label_contains_distance_location_and_id() -> None:
    label = OsservaprezziCarburantiConfigFlow._format_candidate_label(_candidate())

    assert label == "1.2 km · Station · Via Roma 1 · Brand · Stradale · ID 123"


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


def test_candidate_label_caps_long_chip_text() -> None:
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

    assert len(label) <= 64
    assert "Via con un indirizzo" in label
    assert "Un marchio" not in label
    assert label.endswith(" · ID 987654")


def _registry_manager(
    stations: tuple[dict[str, Any], ...],
    *,
    stale: bool = False,
) -> MagicMock:
    manager = MagicMock()
    manager.registry_station_types = MagicMock(return_value=("Stradale", "Autostradale"))
    manager.async_ensure_registry = AsyncMock(
        return_value=RegistrySnapshot(
            stations=stations,
            updated_at=datetime(2026, 7, 28, tzinfo=UTC),
            is_stale=stale,
        )
    )
    return manager


@pytest.mark.parametrize(
    ("radius_input", "radius_km"),
    [
        ({"location": {CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5, "radius": 3500}}, 3.5),
        ({"location": {CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5, "radius": 200_000}}, 200),
        ({"location": {CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5}}, DEFAULT_RADIUS_KM),
        ({CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5, CONF_RADIUS_KM: 5}, 5),
        (
            {"location": {CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5, "radius": None}},
            DEFAULT_RADIUS_KM,
        ),
    ],
)
def test_config_flow_coordinates_search_with_filters(
    monkeypatch: pytest.MonkeyPatch,
    radius_input: dict[str, Any],
    radius_km: float,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = _registry_manager(
        (
            {
                "id": "123",
                "name": "Stazione Città",
                "station_type": "Stradale",
                "latitude": 41.9,
                "longitude": 12.5,
            },
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(
        flow.async_step_coordinates(
            {
                **radius_input,
                CONF_RESULT_LIMIT: 5,
                CONF_TEXT_FILTER: "citta",
                CONF_STATION_TYPE: "strada",
            }
        )
    )

    assert result["step_id"] == "select_station"
    assert result["description_placeholders"]["result_count"] == "1"
    search = flow.hass.async_add_executor_job.await_args.args[0]
    assert search.keywords["radius_km"] == radius_km


@pytest.mark.parametrize(
    "user_input",
    [
        {
            CONF_LATITUDE: 91,
            CONF_LONGITUDE: 12.5,
            CONF_RADIUS_KM: 5,
        },
        {
            CONF_LATITUDE: "bad",
            CONF_LONGITUDE: 12.5,
            CONF_RADIUS_KM: 5,
        },
        {"location": {CONF_LATITUDE: 91, CONF_LONGITUDE: 12.5, "radius": 250_000}},
        {"location": {CONF_LATITUDE: 41.9}},
    ],
)
def test_config_flow_coordinates_rejects_invalid_location(
    monkeypatch: pytest.MonkeyPatch,
    user_input: dict[str, Any],
) -> None:
    flow = _make_config_flow(monkeypatch)

    result = asyncio.run(flow.async_step_coordinates(user_input))

    assert result["errors"] == {"base": "invalid_location"}


@pytest.mark.parametrize(
    "radius",
    [0, -100, 200_001, True, "bad", [], 10**1000, float("nan"), float("inf")],
)
def test_config_flow_coordinates_rejects_invalid_radius(monkeypatch, radius):
    flow = _make_config_flow(monkeypatch)

    result = asyncio.run(
        flow.async_step_coordinates(
            {"location": {CONF_LATITUDE: 41.9, CONF_LONGITUDE: 12.5, "radius": radius}}
        )
    )

    assert result["errors"] == {"base": "invalid_radius"}
    flow.hass.async_add_executor_job.assert_not_awaited()


def test_config_flow_uses_probatio_on_ha_2026_10(monkeypatch):
    probatio = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "probatio", probatio)
    monkeypatch.setattr(sys.modules["homeassistant.const"], "MINOR_VERSION", 10)
    spec = spec_from_file_location(
        f"{config_flow.__package__}._probatio_flow", config_flow.__file__
    )
    assert spec is not None
    assert spec.loader is not None
    flow_module = module_from_spec(spec)
    spec.loader.exec_module(flow_module)
    assert flow_module.vol is probatio


def test_config_flow_coordinates_schema(monkeypatch):
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = 41.9
    flow.hass.config.longitude = 12.5
    selector = MagicMock()
    monkeypatch.setattr(config_flow, "LocationSelector", selector)
    schema = MagicMock()
    monkeypatch.setattr(
        config_flow,
        "vol",
        SimpleNamespace(
            Required=lambda field, **kwargs: field,
            Optional=lambda field, **kwargs: field,
            Schema=schema,
        ),
    )

    asyncio.run(flow.async_step_coordinates())

    fields = schema.call_args.args[0]
    assert CONF_RADIUS_KM not in fields
    assert fields["location"] is selector.return_value
    selector.assert_called_once_with({"radius": True})


def test_config_flow_coordinates_registry_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = MagicMock()
    manager.registry_station_types = MagicMock(return_value=())
    manager.async_ensure_registry = AsyncMock(side_effect=RegistryUnavailableError("offline"))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(
        flow.async_step_coordinates(
            {
                CONF_LATITUDE: 41.9,
                CONF_LONGITUDE: 12.5,
                CONF_RADIUS_KM: 5,
            }
        )
    )

    assert result["errors"] == {"base": "registry_unavailable"}


def test_config_flow_area_search_and_selection_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = _registry_manager(
        (
            {
                "id": "123",
                "name": "Station",
                "municipality": "Roma",
                "province": "RM",
            },
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(
        flow.async_step_area(
            {
                CONF_MUNICIPALITY: "Roma",
                CONF_PROVINCE: "RM",
                CONF_RESULT_LIMIT: 10,
            }
        )
    )
    assert result["step_id"] == "select_station"

    flow._nearby_candidates = ()
    result = asyncio.run(flow.async_step_select_station())
    assert result["step_id"] == "area"


def test_config_flow_area_reports_no_results_and_registry_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = _registry_manager(())
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(flow.async_step_area({CONF_MUNICIPALITY: "Roma"}))
    assert result["errors"] == {"base": "no_stations_found"}

    manager.async_ensure_registry = AsyncMock(side_effect=RegistryUnavailableError("offline"))
    result = asyncio.run(flow.async_step_area({CONF_MUNICIPALITY: "Roma"}))
    assert result["errors"] == {"base": "registry_unavailable"}


def test_config_flow_area_accepts_custom_result_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _make_config_flow(monkeypatch)
    manager = _registry_manager(
        (
            {
                "id": "123",
                "name": "Station",
                "municipality": "Roma",
            },
        )
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )

    result = asyncio.run(
        flow.async_step_area(
            {
                CONF_MUNICIPALITY: "Roma",
                CONF_RESULT_LIMIT: 3,
            }
        )
    )

    assert result["step_id"] == "select_station"


@pytest.mark.parametrize(
    ("step", "user_input"),
    [
        ("area", {CONF_MUNICIPALITY: "Roma", CONF_RESULT_LIMIT: 0}),
        (
            "home",
            {CONF_RADIUS_KM: 0, CONF_RESULT_LIMIT: 20},
        ),
        (
            "home",
            {CONF_RADIUS_KM: 5, CONF_RESULT_LIMIT: 0},
        ),
    ],
)
def test_config_flow_rejects_out_of_range_search_values(
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    user_input: dict[str, Any],
) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = 41.9
    flow.hass.config.longitude = 12.5
    if step == "area":
        manager = _registry_manager(())
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
            lambda hass: manager,
        )

    result = asyncio.run(getattr(flow, f"async_step_{step}")(user_input))

    assert result["errors"] == {"base": "unknown"}


@pytest.mark.parametrize(
    ("step", "values"),
    [
        ("home", {CONF_RADIUS_KM: 17, CONF_TEXT_FILTER: "Eni", CONF_RESULT_LIMIT: 9}),
        ("coordinates", {CONF_LATITUDE: 91, CONF_LONGITUDE: 12, CONF_RADIUS_KM: 8}),
        ("area", {CONF_MUNICIPALITY: "Roma", CONF_PROVINCE: "RM", CONF_TEXT_FILTER: "Eni"}),
    ],
)
def test_search_retains_values_after_failure(monkeypatch, step, values) -> None:
    flow = _make_config_flow(monkeypatch)
    flow.hass.config.latitude = None
    flow.hass.config.longitude = None
    manager = MagicMock()
    manager.registry_station_types = MagicMock(return_value=())
    manager.async_ensure_registry = AsyncMock(side_effect=RegistryUnavailableError("offline"))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_shared_csv_manager",
        lambda hass: manager,
    )
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, values: schema)
    result = asyncio.run(getattr(flow, f"async_step_{step}")(values))
    assert result["errors"]
    assert flow.add_suggested_values_to_schema.call_args.args[1] == values
    asyncio.run(getattr(flow, f"async_step_{step}")())
    assert flow.add_suggested_values_to_schema.call_args.args[1] == values


def test_selection_excludes_configured_stations_and_retains_failed_choices(monkeypatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"), _candidate("456"))
    flow._async_current_entries.return_value = [MagicMock(data={CONF_STATION_ID: "456"})]
    selector_config = MagicMock(side_effect=lambda **kwargs: kwargs)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.SelectSelectorConfig",
        selector_config,
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.SelectOptionDict",
        lambda **kwargs: kwargs,
    )
    validate = AsyncMock(side_effect=CannotConnect("offline"))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station", validate
    )
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, values: schema)
    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123", "456"]}))
    assert result["errors"] == {"base": "station_validation_failed"}
    assert result["description_placeholders"]["failed_station"] == "Station"
    assert result["description_placeholders"]["failed_station_id"] == "123"
    assert [option["value"] for option in selector_config.call_args.kwargs["options"]] == ["123"]
    assert flow.add_suggested_values_to_schema.call_args.args[1] == {CONF_STATION_ID: ["123"]}
    validate.assert_awaited_once_with(flow.hass, "123")


def test_all_configured_returns_to_search_without_validation(monkeypatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"),)
    flow._search_step_id = "area"
    values = {CONF_MUNICIPALITY: "Roma", CONF_RESULT_LIMIT: 11}
    flow._search_inputs["area"] = values
    flow._async_current_entries.return_value = [MagicMock(data={CONF_STATION_ID: "123"})]
    validate = AsyncMock()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station", validate
    )
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, values: schema)
    result = asyncio.run(flow.async_step_select_station())
    assert result["step_id"] == "area"
    assert result["errors"] == {"base": "all_stations_configured"}
    assert flow.add_suggested_values_to_schema.call_args.args[1] == values
    validate.assert_not_awaited()


def test_long_label_without_address_keeps_distance_and_id() -> None:
    candidate = StationCandidate("123", "Station " * 20, None, None, None, None, None, 12.5)
    label = OsservaprezziCarburantiConfigFlow._format_candidate_label(candidate)
    assert len(label) <= 64
    assert label.startswith("12 km · ")
    assert label.endswith(" · ID 123")


def test_stale_selection_of_only_configured_station_is_rejected(monkeypatch) -> None:
    """Handle a stale client selection while other stations remain addable."""
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"), _candidate("456"))
    flow._async_current_entries.return_value = [MagicMock(data={CONF_STATION_ID: "123"})]
    validate = AsyncMock()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station", validate
    )
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, values: schema)
    result = asyncio.run(flow.async_step_select_station({CONF_STATION_ID: ["123"]}))
    assert result["errors"] == {"base": "already_configured"}
    assert flow.add_suggested_values_to_schema.call_args.args[1] == {CONF_STATION_ID: []}
    validate.assert_not_awaited()


def test_selection_reports_when_result_limit_caps_candidates(monkeypatch) -> None:
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate("123"),)
    flow._result_limit = 1

    result = asyncio.run(flow.async_step_select_station())

    assert result["description_placeholders"]["result_limit"] == "1"
    assert len(flow._nearby_candidates) == 1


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
        (CannotConnect("offline"), "cannot_connect"),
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


@pytest.mark.parametrize("step", ["station_id", "select_station"])
def test_station_steps_report_rate_limits(monkeypatch, step):
    flow = _make_config_flow(monkeypatch)
    if step == "reconfigure":
        flow._get_reconfigure_entry.return_value = MagicMock(
            entry_id="entry", data={CONF_STATION_ID: "123"}
        )
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
            AsyncMock(side_effect=RateLimited("wait")),
        )
    else:
        flow._nearby_candidates = (_candidate(),)
        monkeypatch.setattr(
            flow,
            "_async_create_station_entry"
            if step == "station_id"
            else "_async_create_selected_stations",
            AsyncMock(side_effect=RateLimited("wait")),
        )
        monkeypatch.setattr(
            "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
            AsyncMock(return_value={"name": "Station"}),
        )
    result = asyncio.run(getattr(flow, f"async_step_{step}")({CONF_STATION_ID: "123"}))
    assert result["errors"] == {
        ("base" if step == "select_station" else CONF_STATION_ID): "rate_limited"
    }


def test_selection_accepts_list_input(monkeypatch):
    flow = _make_config_flow(monkeypatch)
    flow._nearby_candidates = (_candidate(),)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station",
        AsyncMock(return_value={"name": "Station"}),
    )
    step = flow.async_step_select_station
    result = asyncio.run(step({CONF_STATION_ID: ["123"]}))
    assert result["type"] == "create_entry"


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
    flow.async_create_entry = MagicMock(
        side_effect=lambda **kwargs: {"type": "create_entry", **kwargs}
    )
    flow.async_show_menu = MagicMock(side_effect=lambda **kwargs: {"type": "menu", **kwargs})
    flow.async_show_form = MagicMock(side_effect=lambda **kwargs: {"type": "form", **kwargs})
    flow.async_abort = MagicMock(side_effect=lambda **kwargs: {"type": "abort", **kwargs})
    flow.async_update_and_abort = MagicMock(
        side_effect=lambda *args, **kwargs: {"type": "abort", **kwargs}
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.validate_cron_expression",
        lambda cron: cron == "0 6 * * *",
    )
    return flow, entry, station


def test_station_subentry_add_and_duplicate(monkeypatch):
    flow, _, _ = _make_station_flow(monkeypatch)
    validate = AsyncMock(return_value={"name": "Station"})
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow._validate_station", validate
    )
    assert asyncio.run(flow.async_step_user())["type"] == "menu"
    assert (
        asyncio.run(flow.async_step_user({CONF_STATION_ID: "123"}))["reason"]
        == "already_configured"
    )
    result = asyncio.run(flow.async_step_user({CONF_STATION_ID: "456"}))
    assert result == {
        "type": "create_entry",
        "title": "Station",
        "data": {CONF_STATION_ID: "456"},
        "unique_id": "456",
    }


def test_station_subentry_reconfigure(monkeypatch):
    flow, entry, station = _make_station_flow(monkeypatch)
    assert asyncio.run(flow.async_step_reconfigure())["menu_options"] == [
        "station_settings",
        "change_station",
    ]
    assert asyncio.run(flow.async_step_change_station())["menu_options"] == [
        "home",
        "coordinates",
        "zone",
        "area",
        "station_id",
    ]
    station.data[CONF_TRACKED_SERVICE_MODES] = ["servito"]
    station.data[CONF_CRON_EXPRESSION] = "0 6 * * *"
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_next_run_time",
        lambda cron: datetime(2026, 10, 19, 6, tzinfo=UTC),
    )
    form = asyncio.run(flow.async_step_station_settings())
    assert form["description_placeholders"] == {"next_run": "2026-10-19 06:00 UTC"}
    values = {
        CONF_REFRESH_SCHEDULE: "custom",
        CONF_PRICE_STALE_HOURS: "48",
        CONF_TRACKED_FUELS: ["HVO"],
        CONF_TRACKED_SERVICE_MODES: ["servito", "self"],
    }
    assert asyncio.run(flow.async_step_station_settings(values))["step_id"] == "custom_cron"
    assert asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: "bad"}))["errors"] == {
        CONF_CRON_EXPRESSION: "invalid_cron_expression"
    }
    result = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: " 0 6 * * * "}))
    assert result["data"] == {
        CONF_STATION_ID: "123",
        CONF_CRON_EXPRESSION: "0 6 * * *",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_FUELS: ["HVO"],
        CONF_TRACKED_SERVICE_MODES: ["served", "self"],
    }
    flow.async_update_and_abort.assert_called_once_with(entry, station, data=result["data"])


@pytest.mark.parametrize(
    ("schedule", "cron"),
    [
        ("daily", "30 8 * * *"),
        ("twice_daily", "30 7,19 * * *"),
        ("every_six_hours", "0 */6 * * *"),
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


@pytest.mark.parametrize("stale_hours", [48, 72])
def test_station_settings_store_only_hub_overrides(monkeypatch, stale_hours):
    flow, entry, station = _make_station_flow(monkeypatch)
    entry.options = {
        CONF_CRON_EXPRESSION: "0 6 * * *",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_FUELS: ["Benzina", "Gasolio"],
        CONF_TRACKED_SERVICE_MODES: ["self", "served"],
    }
    required = MagicMock()
    optional = MagicMock()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.vol",
        MagicMock(Required=required, Optional=optional),
    )
    next_run = MagicMock(return_value=datetime(2026, 10, 19, 6, tzinfo=UTC))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_next_run_time", next_run
    )
    settings_form = asyncio.run(flow.async_step_station_settings())
    assert settings_form["description_placeholders"] == {"next_run": "2026-10-19 06:00 UTC"}
    next_run.assert_called_once_with("0 6 * * *")
    next_run.reset_mock()
    required.assert_any_call(CONF_REFRESH_SCHEDULE, default="custom")
    required.assert_any_call(CONF_PRICE_STALE_HOURS, default="48")
    optional.assert_any_call(CONF_TRACKED_FUELS, default=["Benzina", "Gasolio"])
    optional.assert_any_call(CONF_TRACKED_SERVICE_MODES, default=["self", "served"])

    station.data.update({CONF_PRICE_STALE_HOURS: 24, "metadata": "preserved"})
    form = asyncio.run(
        flow.async_step_station_settings(
            {
                CONF_REFRESH_SCHEDULE: "custom",
                CONF_PRICE_STALE_HOURS: str(stale_hours),
                CONF_TRACKED_FUELS: [" gasolio ", "benzina"],
                CONF_TRACKED_SERVICE_MODES: ["served", "self"],
            }
        )
    )
    assert form["step_id"] == "custom_cron"
    assert form["description_placeholders"] == {"next_run": "2026-10-19 06:00 UTC"}
    next_run.assert_called_once_with("0 6 * * *")
    required.assert_called_with(CONF_CRON_EXPRESSION, default="0 6 * * *")
    result = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: "0 6 * * *"}))
    expected = {CONF_STATION_ID: "123", "metadata": "preserved"}
    if stale_hours == 72:
        expected[CONF_PRICE_STALE_HOURS] = 72
    assert result["data"] == expected


@pytest.mark.parametrize("data", [None, {"fuels": {"hvo_servito": {}, "hvo_self": {}}}])
def test_station_fuel_options(monkeypatch, data):
    flow, entry, _ = _make_station_flow(monkeypatch)
    entry.runtime_data = MagicMock(stations={"sub": MagicMock(coordinator=MagicMock(data=data))})
    expected = ["benzina", "Premium", "Gasolio", "GPL", "Metano"]
    if data:
        expected.append("HVO")
    assert flow._fuel_options(["benzina", "Premium", "BENZINA"]) == expected
    entry.runtime_data.stations.clear()
    assert flow._fuel_options([]) == ["Benzina", "Gasolio", "GPL", "Metano"]


def test_station_replacement_updates_existing_subentry(monkeypatch):
    flow, entry, station = _make_station_flow(monkeypatch)
    flow.context = {"source": "reconfigure"}
    delete_issue = MagicMock()
    monkeypatch.setattr(config_flow.issue_registry, "async_delete_issue", delete_issue)
    result = asyncio.run(
        flow._async_create_selected_stations(["456"], {"456": {"name": "New Station"}})
    )
    assert result == {
        "type": "abort",
        "title": "New Station",
        "unique_id": "456",
        "data_updates": {CONF_STATION_ID: "456"},
    }
    flow.async_update_and_abort.assert_called_once_with(
        entry,
        station,
        title="New Station",
        unique_id="456",
        data_updates={CONF_STATION_ID: "456"},
    )
    delete_issue.assert_called_once_with(flow.hass, config_flow.DOMAIN, "station_not_found_sub")


def test_hub_flow_reports_supported_station_type(monkeypatch):
    from custom_components.osservaprezzi_carburanti.config_flow import StationSubentryFlow

    flow = _make_config_flow(monkeypatch)
    del flow._configured_station_ids
    assert flow._configured_station_ids() == set()
    assert flow.async_get_supported_subentry_types(MagicMock()) == {"station": StationSubentryFlow}


def test_station_selection_rechecks_duplicates(monkeypatch):
    flow, _, _ = _make_station_flow(monkeypatch)
    result = asyncio.run(
        flow._async_create_selected_stations(["123"], {"123": {"name": "Station"}})
    )
    assert result == {"type": "abort", "reason": "already_configured"}


@pytest.mark.parametrize("stale", ["invalid", "5"])
def test_station_settings_reject_invalid_values(monkeypatch, stale):
    flow, _, _ = _make_station_flow(monkeypatch)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_next_run_time",
        MagicMock(side_effect=config_flow.CronSimError),
    )
    result = asyncio.run(
        flow.async_step_station_settings(
            {
                CONF_REFRESH_SCHEDULE: "invalid",
                CONF_PRICE_STALE_HOURS: stale,
            }
        )
    )
    assert result["errors"] == {
        CONF_REFRESH_SCHEDULE: "invalid_schedule",
        CONF_PRICE_STALE_HOURS: "invalid_stale_hours",
    }
    assert result["description_placeholders"] == {"next_run": "—"}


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


def test_hub_options_custom_schedule_preserves_settings(monkeypatch):
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.validate_cron_expression",
        lambda value: value == "0 6 * * 1-5",
    )
    next_run = MagicMock(return_value=datetime(2026, 10, 19, 8, 30, tzinfo=UTC))
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.get_next_run_time", next_run
    )
    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    flow.config_entry = MagicMock(options={"legacy": "preserved"}, runtime_data=None)

    form = asyncio.run(flow.async_step_init())
    assert form["step_id"] == "init"
    assert form["description_placeholders"] == {"next_run": "2026-10-19 08:30 UTC"}
    settings = {
        CONF_PRICE_STALE_HOURS: "48",
        CONF_TRACKED_FUELS: ["HVO"],
        CONF_TRACKED_SERVICE_MODES: ["servito", "SELF"],
        "market_summary_enabled": False,
        "market_summary_fuels": ["Metano"],
        "market_summary_service_mode": "served",
        "market_summary_exclude_stale": False,
    }
    custom_form = asyncio.run(
        flow.async_step_init(
            {
                **settings,
                CONF_REFRESH_SCHEDULE: "custom",
                CONF_TRACKED_FUELS: [" HVO ", "hvo", "   "],
                "market_summary_fuels": [" Metano ", "metano!", "---", "   "],
            }
        )
    )
    assert custom_form["step_id"] == "custom_cron"
    assert custom_form["description_placeholders"] == form["description_placeholders"]
    invalid = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: "noon"}))
    assert invalid["errors"] == {CONF_CRON_EXPRESSION: "invalid_cron_expression"}
    assert invalid["description_placeholders"] == form["description_placeholders"]
    valid = asyncio.run(flow.async_step_custom_cron({CONF_CRON_EXPRESSION: " 0 6 * * 1-5 "}))
    assert valid["data"] == {
        **settings,
        "legacy": "preserved",
        CONF_CRON_EXPRESSION: "0 6 * * 1-5",
        CONF_PRICE_STALE_HOURS: 48,
        CONF_TRACKED_SERVICE_MODES: ["served", "self"],
    }
    assert [call.args for call in next_run.call_args_list] == [("30 8 * * *",)] * 3


@pytest.mark.parametrize(
    ("schedule", "stale", "errors"),
    [
        ("invalid", "24", {CONF_REFRESH_SCHEDULE: "invalid_schedule"}),
        ("daily", "invalid", {CONF_PRICE_STALE_HOURS: "invalid_stale_hours"}),
        ("custom", "5", {CONF_PRICE_STALE_HOURS: "invalid_stale_hours"}),
    ],
)
def test_hub_options_reject_invalid_settings(schedule, stale, errors):
    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    flow.config_entry = MagicMock(options={CONF_CRON_EXPRESSION: "0 6 * * *"}, runtime_data=None)
    form = asyncio.run(
        flow.async_step_init({CONF_REFRESH_SCHEDULE: schedule, CONF_PRICE_STALE_HOURS: stale})
    )
    assert form["step_id"] == "init"
    assert form["errors"] == errors


def test_hub_options_offer_reported_and_saved_fuels(monkeypatch):
    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    stations = {
        "one": MagicMock(coordinator=MagicMock(data={"fuels": {"hvo_self": {}}})),
        "two": MagicMock(
            coordinator=MagicMock(data={"fuels": {"hvo_servito": {}, "diesel+_self": {}}})
        ),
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

    optional = MagicMock()
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.config_flow.vol.Optional", optional
    )

    asyncio.run(flow.async_step_init())

    optional.assert_any_call(CONF_TRACKED_FUELS, default=["hvo", "Premium", "premium"])
    optional.assert_any_call(CONF_TRACKED_SERVICE_MODES, default=[])
    optional.assert_any_call(CONF_MARKET_SUMMARY_FUELS, default=[])

    assert selector_config.call_args_list[2].kwargs["options"] == [
        "hvo",
        "Premium",
        "Benzina",
        "Gasolio",
        "GPL",
        "Metano",
        "Diesel+",
    ]


def test_hub_options_save_preset():
    flow = OsservaprezziCarburantiConfigFlow.async_get_options_flow(None)
    flow.config_entry = MagicMock(options={})
    result = asyncio.run(
        flow.async_step_init(
            {CONF_REFRESH_SCHEDULE: "every_six_hours", CONF_PRICE_STALE_HOURS: "24"}
        )
    )
    assert result["data"] == {
        CONF_CRON_EXPRESSION: "0 */6 * * *",
        CONF_PRICE_STALE_HOURS: 24,
        CONF_TRACKED_SERVICE_MODES: [],
    }
