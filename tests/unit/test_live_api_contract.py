"""Opt-in smoke tests against the live Osservaprezzi API."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import sys
import time
from unittest.mock import MagicMock

import aiohttp
import pytest

sys.path.insert(0, ".")

from typing import TYPE_CHECKING

from custom_components.osservaprezzi_carburanti import api, csv_manager
from custom_components.osservaprezzi_carburanti.api import fetch_station_data
from custom_components.osservaprezzi_carburanti.const import CSV_URL
from custom_components.osservaprezzi_carburanti.csv_manager import CSVStationManager

if TYPE_CHECKING:
    from custom_components.osservaprezzi_carburanti.models import (
        StationPayload,
    )

LIVE_API_ENV = "OSSERVAPREZZI_LIVE_API"
KNOWN_STATION_ID = os.environ.get("OSSERVAPREZZI_LIVE_STATION_ID", "54233")
_LOGGER = logging.getLogger(__name__)

pytestmark = pytest.mark.skipif(
    os.environ.get(LIVE_API_ENV) != "1",
    reason=f"set {LIVE_API_ENV}=1 to run live upstream contract tests",
)


async def _fetch_station_data_with_retry(hass: object, station_id: str) -> StationPayload:
    for attempt in (1, 2):
        started_at = time.monotonic()
        try:
            return await fetch_station_data(hass, station_id, timeout=20)
        except (aiohttp.ClientConnectionError, TimeoutError) as err:
            elapsed = time.monotonic() - started_at
            _LOGGER.warning(
                "Live API request for station %s failed on attempt %s/2 after %.1fs (%s)",
                station_id,
                attempt,
                elapsed,
                type(err).__name__,
            )
            if attempt == 2:
                raise
            await asyncio.sleep(5)

    raise AssertionError("unreachable")


def test_live_station_api_shape_is_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _run() -> None:
        async with aiohttp.ClientSession() as session:
            monkeypatch.setattr(api, "async_get_clientsession", MagicMock(return_value=session))
            payload = await _fetch_station_data_with_retry(MagicMock(), KNOWN_STATION_ID)

        assert payload["id"] == int(KNOWN_STATION_ID)
        assert isinstance(payload.get("name"), str)
        assert isinstance(payload.get("fuels"), list)
        assert payload["fuels"]
        first_fuel = payload["fuels"][0]
        for key in ("name", "price", "fuelId", "isSelf", "serviceAreaId"):
            assert key in first_fuel
        assert isinstance(payload.get("orariapertura"), list)
        assert isinstance(payload.get("services"), list)

    asyncio.run(_run())


async def _fetch_registry_with_retry(session: aiohttp.ClientSession) -> str:
    for attempt in (1, 2):
        try:
            async with session.get(CSV_URL, timeout=aiohttp.ClientTimeout(total=20)) as response:
                # Retry upstream errors, but require 200 even for other successful statuses.
                if response.status >= 500:
                    response.raise_for_status()
                assert response.status == 200, f"Registry returned HTTP {response.status}"
                return await response.text()
        except (aiohttp.ClientConnectionError, aiohttp.ClientResponseError, TimeoutError) as err:
            if attempt == 2:
                raise
            _LOGGER.warning("Live registry request failed, retrying: %s", err)
            await asyncio.sleep(5)

    raise AssertionError("unreachable")


def test_live_registry_csv_is_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _run() -> str:
        async with aiohttp.ClientSession() as session:
            return await _fetch_registry_with_retry(session)

    content = asyncio.run(_run())
    lines = content.splitlines()
    assert len(lines) >= 3, "Expected a preamble, header, and station rows"
    monkeypatch.setattr(csv_manager, "async_get_clientsession", MagicMock())
    manager = CSVStationManager(MagicMock())
    success, separator, stations, _extraction_date = manager._parse_csv_content_to_cache(
        io.StringIO(content)
    )
    assert separator in {"|", ";"}
    columns = manager._build_column_indices(lines[1], separator)
    assert all(index >= 0 for index in columns.values()), f"Unexpected CSV header: {lines[1]}"
    assert success, "The integration could not parse the live registry"
    assert stations
