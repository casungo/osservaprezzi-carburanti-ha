"""Tests for the per-station refresh action."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry

from custom_components.osservaprezzi_carburanti import api
from custom_components.osservaprezzi_carburanti.button import (
    HubRefreshAllButton,
    HubUpdateCsvButton,
    StationRefreshButton,
    async_setup_entry,
)
from custom_components.osservaprezzi_carburanti.const import DOMAIN


def test_button_allows_retry_after_failed_refresh() -> None:
    """Surface a failed request without disabling the retry action."""
    coordinator = MagicMock(
        data=None,
        subentry=MagicMock(data={"station_id": "123"}),
        last_update_success=False,
        last_refresh_from_cache=False,
        async_request_manual_refresh=AsyncMock(),
    )
    entry = MagicMock()
    entry.runtime_data.stations = {"subentry": MagicMock(coordinator=coordinator)}
    add_entities = MagicMock()
    asyncio.run(async_setup_entry(MagicMock(), entry, add_entities))
    (button,) = add_entities.call_args.args[0]
    assert add_entities.call_args.kwargs == {"config_subentry_id": "subentry"}
    assert isinstance(button, StationRefreshButton)

    with pytest.raises(HomeAssistantError):
        asyncio.run(button.async_press())
    assert button.available is True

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

    button = HubRefreshAllButton(entry)
    button.hass = MagicMock()
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(button.async_press())

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "station_refresh_failed"
    assert raised.value.translation_placeholders == {"count": "3"}
    for coordinator in coordinators:
        coordinator.async_request_manual_refresh.assert_awaited_once()


def test_hub_csv_update_forces_refresh_and_translates_failures(monkeypatch) -> None:
    error = RuntimeError("cache failure")
    update = AsyncMock(side_effect=error)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.button.get_shared_csv_manager",
        lambda hass: MagicMock(async_update_csv_data=update),
    )
    delete_issue = MagicMock()
    monkeypatch.setattr(issue_registry, "async_delete_issue", delete_issue)
    button = HubUpdateCsvButton()
    button.hass = MagicMock()
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(button.async_press())

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "cache_update_failed"
    assert raised.value.__cause__ is error
    delete_issue.assert_not_called()
    update.assert_awaited_once_with(force_update=True)


def test_hub_refresh_skips_remaining_stations_after_long_429_backoff():
    entry = MagicMock()
    button = HubRefreshAllButton(entry)
    button.hass = MagicMock()

    async def rate_limited():
        await api._apply_rate_limit_backoff(button.hass, api.INTERACTIVE_MAX_WAIT_SECONDS + 5)

    first = MagicMock(
        async_request_manual_refresh=AsyncMock(side_effect=rate_limited),
        last_update_success=False,
        last_refresh_from_cache=False,
    )
    second = MagicMock(async_request_manual_refresh=AsyncMock())
    entry.runtime_data.stations = {
        "first": MagicMock(coordinator=first),
        "second": MagicMock(coordinator=second),
    }

    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(button.async_press())

    assert raised.value.translation_placeholders == {"count": "2"}
    first.async_request_manual_refresh.assert_awaited_once()
    second.async_request_manual_refresh.assert_not_awaited()
