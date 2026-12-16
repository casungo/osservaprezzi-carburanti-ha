"""Real Home Assistant regressions for coordinator cache handling."""

from __future__ import annotations

import asyncio
import logging
from types import MappingProxyType, SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, call

import aiohttp
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigSubentry

from custom_components.osservaprezzi_carburanti import coordinator as coordinator_module
from custom_components.osservaprezzi_carburanti.api import INTERACTIVE_MAX_WAIT_SECONDS
from custom_components.osservaprezzi_carburanti.const import CONF_STATION_ID, DOMAIN
from custom_components.osservaprezzi_carburanti.coordinator import (
    CarburantiDataUpdateCoordinator,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def _cached_payload(station_id: int | str) -> dict[str, object]:
    """Return a minimal structurally valid persisted payload."""
    return {
        "station_info": {"id": station_id, "name": "Station"},
        "fuels": {},
        "services": [],
        "opening_hours": [],
        "last_update": "2026-10-05T12:00:00+02:00",
    }


async def test_restore_accepts_numeric_station_id_and_rejects_mismatch(
    hass: HomeAssistant,
) -> None:
    """Restore validates the payload shape and configured station identity."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Station",
        unique_id="station_123",
        data={},
    )
    entry.add_to_hass(hass)
    subentry = ConfigSubentry(
        data=MappingProxyType({CONF_STATION_ID: "123"}),
        subentry_type="station",
        title="Station",
        unique_id="123",
    )
    hass.config_entries.async_add_subentry(entry, subentry)
    coordinator = CarburantiDataUpdateCoordinator(hass, entry, subentry, MagicMock())
    assert coordinator.config_entry is entry
    assert coordinator.subentry is subentry
    assert coordinator._store.key == f"{DOMAIN}.{subentry.subentry_id}.data"
    coordinator._store.async_load = AsyncMock(return_value=_cached_payload(123))

    await coordinator.async_restore()

    assert coordinator.data == _cached_payload(123)
    # Restored data is cached data: it counts as such until a live refresh succeeds.
    assert coordinator.last_refresh_from_cache is True

    coordinator._store.async_load = AsyncMock(return_value=_cached_payload(456))
    coordinator.data = None
    await coordinator.async_restore()

    assert coordinator.data is None


@pytest.mark.parametrize("station_disappears", [False, True])
async def test_refresh_keeps_last_data_and_logs_recovery(
    hass, monkeypatch, caplog, station_disappears
):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    subentry = ConfigSubentry(
        data=MappingProxyType({CONF_STATION_ID: "123"}),
        subentry_type="station",
        title="Station",
        unique_id="123",
    )
    hass.config_entries.async_add_subentry(entry, subentry)
    csv_manager = MagicMock()
    csv_manager.get_station_by_id.return_value = {}
    coordinator = CarburantiDataUpdateCoordinator(hass, entry, subentry, csv_manager)
    error = aiohttp.ClientConnectionError("temporary")
    live = {"id": 123, "name": "Station", "fuels": []}
    not_found = aiohttp.ClientResponseError(
        request_info=SimpleNamespace(real_url="https://example.test"),
        history=(),
        status=404,
    )
    fetch = AsyncMock(
        side_effect=[live, error, not_found if station_disappears else error, live, live, error]
    )
    monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch)
    monkeypatch.setattr(coordinator_module, "RETRY_DELAYS", ())
    caplog.set_level(logging.DEBUG, logger=coordinator_module.__name__)

    await coordinator.async_refresh()
    original = coordinator.data
    assert original is not None
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.last_refresh_from_cache
    assert coordinator.data is original

    await coordinator.async_refresh()
    assert coordinator.last_update_success is not station_disappears
    assert coordinator.station_not_found is station_disappears
    assert coordinator.data is original
    if not station_disappears:
        assert coordinator.last_refresh_from_cache

    for _ in range(2):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert not coordinator.last_refresh_from_cache
        assert not coordinator.station_not_found
        assert coordinator.data is not original

    await coordinator.async_refresh()
    assert fetch.await_count == 6

    transitions = [
        record.levelno
        for record in caplog.records
        if record.getMessage().startswith(("Keeping last known data", "Recovered live price"))
        or record.getMessage().endswith("data recovered")
    ]
    if station_disappears:
        assert transitions == [logging.WARNING, logging.INFO, logging.WARNING]
        assert "data recovered" in caplog.text
        assert "Recovered live price" not in caplog.text
    else:
        assert transitions == [logging.WARNING, logging.DEBUG, logging.INFO, logging.WARNING]


@pytest.mark.parametrize("succeeds", [True, False])
async def test_manual_refresh_interrupts_scheduled_retry(hass, monkeypatch, succeeds):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    subentry = ConfigSubentry(
        data=MappingProxyType({CONF_STATION_ID: "123"}),
        subentry_type="station",
        title="Station",
        unique_id="123",
    )
    hass.config_entries.async_add_subentry(entry, subentry)
    csv_manager = MagicMock()
    csv_manager.get_station_by_id.return_value = {}
    coordinator = CarburantiDataUpdateCoordinator(hass, entry, subentry, csv_manager)
    cached = _cached_payload(123)
    coordinator.data = cached
    coordinator._store.async_save = AsyncMock()
    error = aiohttp.ClientConnectionError("temporary")
    live = {"id": 123, "name": "Updated station", "fuels": []}
    fetch = AsyncMock(side_effect=[error, live if succeeds else error])
    monkeypatch.setattr(coordinator_module, "fetch_station_data", fetch)
    retry_delay = 60
    monkeypatch.setattr(coordinator_module, "RETRY_DELAYS", (retry_delay,))

    waiting = asyncio.Event()
    wait_retry_delay = coordinator._async_wait_retry_delay

    async def wait(delay):
        assert delay == pytest.approx(retry_delay, rel=0.15)
        waiting.set()
        return await wait_retry_delay(delay)

    monkeypatch.setattr(coordinator, "_async_wait_retry_delay", wait)
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(coordinator._handle_refresh_interval())
        await asyncio.wait_for(waiting.wait(), 1)
        await asyncio.wait_for(coordinator.async_request_manual_refresh(), 5)
        assert coordinator.last_update_success
        assert coordinator.last_refresh_from_cache is not succeeds
        if succeeds:
            assert coordinator.data["station_info"]["name"] == "Updated station"
        else:
            assert coordinator.data is cached

    assert fetch.await_args_list == [
        call(hass, "123"),
        call(hass, "123", max_wait=INTERACTIVE_MAX_WAIT_SECONDS),
    ]
