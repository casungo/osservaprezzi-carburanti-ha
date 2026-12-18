from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from custom_components.osservaprezzi_carburanti import config_flow, repairs


def test_repair_flow(monkeypatch):
    station = SimpleNamespace(
        subentry_id="one",
        unique_id="1",
        subentry_type="station",
        title="Station One",
        data={"station_id": 1},
    )
    entry = SimpleNamespace(entry_id="hub", subentries={"one": station})
    entries = SimpleNamespace(
        async_entries=MagicMock(return_value=[entry]),
        async_update_subentry=MagicMock(),
        async_remove_subentry=MagicMock(),
    )
    hass = SimpleNamespace(config_entries=entries)
    issue_id = "station_not_found_one"
    flow = asyncio.run(repairs.async_create_fix_flow(hass, issue_id, {"entry_id": "hub"}))
    flow.hass = hass
    flow.async_create_entry = MagicMock(return_value="done")
    flow.async_show_form = MagicMock(return_value="form")
    flow.async_abort = MagicMock(return_value="abort")
    delete_issue = MagicMock()
    monkeypatch.setattr(repairs.issue_registry, "async_delete_issue", delete_issue)
    assert asyncio.run(flow.async_step_station_id({"station_id": " "})) == "form"
    assert flow.async_show_form.call_args.kwargs["errors"] == {"station_id": "invalid_station"}
    duplicate = SimpleNamespace(
        subentry_id="two", subentry_type="station", unique_id=None, data={"station_id": 2}
    )
    entry.subentries["two"] = duplicate
    entry.subentries["three"] = SimpleNamespace(
        subentry_id="three", subentry_type="station", unique_id="3", data={}
    )
    entry.subentries["four"] = SimpleNamespace(
        subentry_id="four", subentry_type="other", unique_id="4", data={"station_id": "4"}
    )
    assert flow._configured_station_ids() == {"1", "2"}
    assert asyncio.run(flow.async_step_station_id({"station_id": "2"})) == "abort"
    flow.async_abort.assert_called_with(reason="already_configured")
    for exc, error in (
        (config_flow.InvalidStation, "invalid_station"),
        (config_flow.RateLimited, "rate_limited"),
        (config_flow.CannotConnect, "cannot_connect"),
    ):
        monkeypatch.setattr(config_flow, "_validate_station", AsyncMock(side_effect=exc))
        assert asyncio.run(flow.async_step_station_id({"station_id": "3"})) == "form"
        assert flow.async_show_form.call_args.kwargs["errors"] == {"station_id": error}

    async def validate_duplicate(hass, station_id):
        duplicate.data["station_id"] = station_id
        return {"name": "new"}

    flow.async_abort.reset_mock()
    monkeypatch.setattr(config_flow, "_validate_station", validate_duplicate)
    assert asyncio.run(flow.async_step_station_id({"station_id": "3"})) == "abort"
    flow.async_abort.assert_called_once_with(reason="already_configured")
    entries.async_update_subentry.assert_not_called()
    delete_issue.assert_not_called()

    assert asyncio.run(flow.async_step_remove_station()) == "form"
    entries.async_remove_subentry.assert_not_called()
    store = MagicMock(async_remove=AsyncMock())
    store_class = MagicMock(return_value=store)
    monkeypatch.setattr(repairs, "Store", store_class)
    assert asyncio.run(flow.async_step_remove_station({})) == "done"
    entries.async_remove_subentry.assert_called_once_with(entry, station.subentry_id)
    store_class.assert_called_once_with(hass, 1, f"{repairs.DOMAIN}.{station.subentry_id}.data")
    store.async_remove.assert_awaited_once()
    delete_issue.assert_called_once_with(hass, repairs.DOMAIN, issue_id)


def test_repair_resolves_station_id_only_within_the_original_hub():
    unrelated_match = SimpleNamespace(
        subentry_type="station", subentry_id="other-station", data={"station_id": "3"}
    )
    unrelated = SimpleNamespace(entry_id="other", subentries={"other-station": unrelated_match})
    other_type = SimpleNamespace(subentry_type="other", subentry_id="missing", data={})
    wrong_station = SimpleNamespace(
        subentry_type="station", subentry_id="y", data={"station_id": "2"}
    )
    match = SimpleNamespace(subentry_type="station", subentry_id="z", data={"station_id": "3"})
    entry = SimpleNamespace(
        entry_id="hub", subentries={"missing": other_type, "y": wrong_station, "z": match}
    )
    flow = repairs.StationNotFoundRepairFlow("hub", "missing", "issue", "3")
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: [unrelated, entry])
    )
    assert flow._find_station() == (entry, match)
    flow.station_id = "4"
    assert flow._find_station() is None
    flow.async_create_entry = MagicMock(return_value="done")
    assert asyncio.run(flow.async_step_remove_station({})) == "done"


def test_repair_flow_missing_station_and_previous_location_paths(monkeypatch):
    # Missing station exits cleanly across init, replace_station, configured IDs, and create.
    missing_flow = repairs.StationNotFoundRepairFlow("hub", "missing", "station_not_found_missing")
    missing_flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: [])
    )
    missing_flow.async_create_entry = MagicMock(return_value="done")
    assert asyncio.run(missing_flow.async_step_init()) == "done"
    assert asyncio.run(missing_flow.async_step_replace_station()) == "done"
    assert missing_flow._configured_station_ids() == set()
    assert asyncio.run(missing_flow._async_create_selected_stations(["10"], {})) == "done"

    # When previous station data with coordinates exists in runtime coordinator,
    # init offers near_previous_location and near_previous_location forwards to coordinates.
    subentry = SimpleNamespace(
        subentry_id="sub1",
        subentry_type="station",
        title="Old Station",
        data={"station_id": "10"},
    )
    coordinator = SimpleNamespace(
        data={
            "station_info": {
                "id": "10",
                "address": "Via Roma 1",
                "municipality": "Roma",
                "province": "RM",
                "latitude": 41.9,
                "longitude": 12.5,
            }
        }
    )
    entry = SimpleNamespace(
        entry_id="hub",
        subentries={"sub1": subentry},
        runtime_data=SimpleNamespace(stations={"sub1": SimpleNamespace(coordinator=coordinator)}),
    )
    flow = repairs.StationNotFoundRepairFlow("hub", "sub1", "station_not_found_sub1")
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: [entry])
    )
    flow.async_show_menu = MagicMock(return_value="menu")
    flow.async_step_coordinates = AsyncMock(return_value="coords")

    assert asyncio.run(flow.async_step_init()) == "menu"
    assert flow.async_show_menu.call_args.kwargs["menu_options"] == [
        "near_previous_location",
        "replace_station",
        "remove_station",
    ]
    assert asyncio.run(flow.async_step_near_previous_location()) == "coords"
    assert flow._search_inputs["coordinates"]["location"]["latitude"] == 41.9

    # Without a previous location, near_previous_location falls back to replace_station.
    flow._previous_station = None
    assert asyncio.run(flow.async_step_near_previous_location()) == "menu"
    assert flow.async_show_menu.call_args.kwargs["step_id"] == "replace_station"
