"""Tests for the per-station refresh action."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry

from custom_components.osservaprezzi_carburanti.button import (
    HubRefreshAllButton,
    HubUpdateCsvButton,
    StationRefreshButton,
    async_setup_entry,
)
from custom_components.osservaprezzi_carburanti.const import CSV_REGISTRY_STALE_ISSUE, DOMAIN


def test_button_setup_and_press_refreshes_only_its_coordinator() -> None:
    """Expose a stable action even before the station has any payload."""
    coordinator = MagicMock(data=None, last_update_success=True, last_refresh_from_cache=False)
    coordinator.async_request_manual_refresh = AsyncMock()
    entry = MagicMock(entry_id="entry", data={"station_id": "123"})
    coordinator.subentry = entry
    coordinator.station_id = entry.data["station_id"]
    entry.runtime_data.stations = {"subentry": MagicMock(coordinator=coordinator)}
    hass = MagicMock(data={DOMAIN: {"entry": {"coordinator": coordinator}}})
    add_entities = MagicMock()

    asyncio.run(async_setup_entry(hass, entry, add_entities))
    hub_entities, station_entities = add_entities.call_args_list
    assert hub_entities.kwargs == {"config_subentry_id": None}
    assert station_entities.kwargs == {"config_subentry_id": "subentry"}
    assert [type(entity) for entity in hub_entities.args[0]] == [
        HubRefreshAllButton,
        HubUpdateCsvButton,
    ]
    button = station_entities.args[0][0]
    assert isinstance(button, StationRefreshButton)
    assert button._attr_unique_id == "123_refresh_prices"
    assert button._attr_translation_key == "refresh_prices"
    assert button.available is True
    assert button.device_info["identifiers"] == {(DOMAIN, "123")}
    asyncio.run(button.async_press())
    coordinator.async_request_manual_refresh.assert_awaited_once()


def test_button_allows_retry_after_failed_refresh() -> None:
    """Surface a failed request without disabling the retry action."""
    coordinator = MagicMock(last_update_success=False, last_refresh_from_cache=False)
    coordinator.async_request_manual_refresh = AsyncMock()
    button = StationRefreshButton(coordinator, MagicMock(data={"station_id": "123"}))
    assert button.available is True
    with pytest.raises(HomeAssistantError):
        asyncio.run(button.async_press())

    coordinator.last_update_success = True
    asyncio.run(button.async_press())
    assert coordinator.async_request_manual_refresh.await_count == 2


def test_button_rejects_refresh_that_only_restored_cached_data() -> None:
    """Do not report success when the coordinator could only use its cache."""
    coordinator = MagicMock(last_update_success=True, last_refresh_from_cache=True)
    coordinator.async_request_manual_refresh = AsyncMock()
    button = StationRefreshButton(coordinator, MagicMock(data={"station_id": "123"}))

    with pytest.raises(HomeAssistantError):
        asyncio.run(button.async_press())

    coordinator.async_request_manual_refresh.assert_awaited_once()


def test_button_propagates_coordinator_exception() -> None:
    coordinator = MagicMock()
    coordinator.async_request_manual_refresh = AsyncMock(side_effect=HomeAssistantError("failed"))
    button = StationRefreshButton(coordinator, MagicMock(data={"station_id": "123"}))
    with pytest.raises(HomeAssistantError, match="failed"):
        asyncio.run(button.async_press())


def test_hub_refresh_counts_failures_and_attempts_every_station() -> None:
    coordinators = [
        MagicMock(
            async_request_manual_refresh=AsyncMock(side_effect=error),
            last_update_success=success,
            last_refresh_from_cache=cached,
        )
        for error, success, cached in [
            (RuntimeError("upstream failure"), True, False),
            (None, False, False),
            (None, True, True),
            (None, True, False),
        ]
    ]
    entry = MagicMock()
    entry.runtime_data.stations = {
        str(index): MagicMock(coordinator=coordinator)
        for index, coordinator in enumerate(coordinators)
    }

    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(HubRefreshAllButton(entry).async_press())

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "station_refresh_failed"
    assert raised.value.translation_placeholders == {"count": "3"}
    for coordinator in coordinators:
        coordinator.async_request_manual_refresh.assert_awaited_once()


@pytest.mark.parametrize("result", [True, False, RuntimeError("cache failure")])
def test_hub_csv_update_forces_refresh_and_translates_failures(monkeypatch, result) -> None:
    update = (
        AsyncMock(side_effect=result)
        if isinstance(result, Exception)
        else AsyncMock(return_value=result)
    )
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.button.get_shared_csv_manager",
        lambda hass: MagicMock(async_update_csv_data=update),
    )
    delete_issue = MagicMock()
    monkeypatch.setattr(issue_registry, "async_delete_issue", delete_issue)
    button = HubUpdateCsvButton()
    button.hass = MagicMock()
    if result is True:
        asyncio.run(button.async_press())
        delete_issue.assert_called_once_with(button.hass, DOMAIN, CSV_REGISTRY_STALE_ISSUE)
    else:
        with pytest.raises(HomeAssistantError) as raised:
            asyncio.run(button.async_press())
        assert raised.value.translation_domain == DOMAIN
        assert raised.value.translation_key == "cache_update_failed"
        delete_issue.assert_not_called()
        if isinstance(result, Exception):
            assert raised.value.__cause__ is result
    update.assert_awaited_once_with(force_update=True)
