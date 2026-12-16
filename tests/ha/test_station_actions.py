"""Home Assistant contracts for station actions and Assist examples."""

from __future__ import annotations

import re
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol
import yaml

from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.osservaprezzi_carburanti.const import DOMAIN
from custom_components.osservaprezzi_carburanti.csv_manager import (
    CSVStationManager,
    RegistrySnapshot,
)
from tests.ha.test_hub import hub
from tests.ha.test_init import _station_payload

DOCS_ASSIST = Path(__file__).resolve().parents[2] / "docs" / "assist.md"


def _assist_yaml_examples() -> list[str]:
    """Return the yaml examples from the Italian Assist guide."""
    return re.findall(r"```yaml\n(.*?)```", DOCS_ASSIST.read_text(encoding="utf-8"), re.S)


@pytest.fixture
async def station_coordinators(hass, monkeypatch):
    async def station_payload(hass, station_id):
        payload = _station_payload(station_id)
        payload["nomeImpianto"] = f"Stazione {station_id}"
        fuel = payload["fuels"][0]
        fuel["price"] = {"123": 1.65, "456": 1.75}[station_id]
        fuel["insertDate"] = dt_util.utcnow().isoformat()
        return payload

    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        station_payload,
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(
        CSVStationManager,
        "get_station_by_id",
        lambda self, station_id: {"latitude": 41.9, "longitude": 12.5},
    )
    entry = hub("123", "456")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return {
        station.station_id: station.coordinator for station in entry.runtime_data.stations.values()
    }


async def test_compare_station_limits_and_navigation(hass, station_coordinators):
    compare = await hass.services.async_call(
        DOMAIN, "compare_stations", {"limit": 1}, blocking=True, return_response=True
    )
    (row,) = compare["ranking"]
    assert row["station_id"] == "123"
    assert row["price"] == 1.65
    assert row["is_30d_low"] is None
    assert row["is_open"] is True
    assert row["last_update"] is not None
    assert row["osservaprezzi_url"].endswith("/123")
    assert row["waze_url"].endswith("&navigate=yes")
    assert row["google_maps_url"].endswith("query=41.9,12.5")
    assert len(compare["stations"]) == 2

    compare = await hass.services.async_call(
        DOMAIN, "compare_stations", {"station_ids": ["456"]}, blocking=True, return_response=True
    )
    assert [row["station_id"] for row in compare["ranking"]] == ["456"]

    for invalid in (False, 0, 1.5, 101):
        with pytest.raises((HomeAssistantError, vol.Invalid), match="between 1 and 100"):
            await hass.services.async_call(
                DOMAIN, "compare_stations", {"limit": invalid}, blocking=True, return_response=True
            )


async def test_registry_counts_after_excluding_configured_stations(hass, monkeypatch):
    # The configured station is present even though the Hub isn't loaded.
    hub("123").add_to_hass(hass)
    assert await async_setup_component(hass, DOMAIN, {})
    stations = tuple(
        {
            "id": station_id,
            "name": f"Stazione {station_id}",
            "municipality": "Roma",
            "station_type": station_type,
            "latitude": 41.9,
            "longitude": 12.5,
        }
        for station_id, station_type in (
            ("123", "Stradale"),
            ("124", "Stradale"),
            ("125", "Stradale"),
            ("126", "Autostradale"),
        )
    )
    monkeypatch.setattr(
        CSVStationManager,
        "async_ensure_registry",
        AsyncMock(
            return_value=RegistrySnapshot(stations=stations, updated_at=None, is_stale=False)
        ),
    )
    result = await hass.services.async_call(
        DOMAIN,
        "search_registry",
        {
            "municipality": "Roma",
            "station_type": "Stradale",
            "limit": 1,
            "exclude_configured": True,
        },
        blocking=True,
        return_response=True,
    )
    assert (result["result_count"], result["total_matches"], result["truncated"]) == (1, 2, True)
    (row,) = result["results"]
    assert row["station_id"] == "124"
    assert row["configured"] is False
    assert (row["latitude"], row["longitude"]) == (41.9, 12.5)
    assert row["google_maps_url"].endswith("query=41.9,12.5")
    assert row["osservaprezzi_url"].endswith("/124")


async def test_refresh_returns_partial_results_only_on_request(
    hass, monkeypatch, station_coordinators
):
    successful, failed = station_coordinators.values()
    refresh = AsyncMock()
    monkeypatch.setattr(successful, "async_request_manual_refresh", refresh)
    monkeypatch.setattr(failed, "async_request_manual_refresh", AsyncMock(side_effect=OSError))
    partial = await hass.services.async_call(
        DOMAIN, "refresh_prices", {"continue_on_error": True}, blocking=True, return_response=True
    )
    assert partial == {
        "refreshed_station_ids": ["123"],
        "refreshed_count": 1,
        "failed_station_ids": ["456"],
        "failed_count": 1,
    }
    with pytest.raises(HomeAssistantError, match=r"1 station refresh\(es\) failed"):
        await hass.services.async_call(DOMAIN, "refresh_prices", blocking=True)
    assert refresh.await_count == 2


async def test_admin_can_clear_one_station_price_cache(
    hass, station_coordinators, hass_read_only_user, hass_admin_user
):
    def disk_state(coordinator):
        # A fresh Store reads the file: the coordinator's instance keeps a
        # pending-write cache that survives async_remove.
        return Store(
            hass, 1, f"{DOMAIN}.{coordinator.subentry.subentry_id}.data", atomic_writes=True
        )

    cleared, preserved = station_coordinators.values()
    original = deepcopy(await disk_state(cleared).async_load())
    other = deepcopy(await disk_state(preserved).async_load())
    assert original["fuels"]["Benzina_self"]["price_history"]
    assert other["fuels"]["Benzina_self"]["price_history"]

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "clear_station_cache",
            {"station_ids": ["123"]},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    with pytest.raises(ServiceValidationError, match="do not match a loaded station"):
        await hass.services.async_call(
            DOMAIN,
            "clear_station_cache",
            {"station_ids": ["123", "999"]},
            blocking=True,
        )
    assert await disk_state(cleared).async_load() == original

    await hass.services.async_call(
        DOMAIN,
        "clear_station_cache",
        {"station_ids": ["123"]},
        blocking=True,
        context=Context(user_id=hass_admin_user.id),
    )
    assert await disk_state(cleared).async_load() is None
    assert cleared.data["fuels"]["Benzina_self"]["price"] == 1.65
    assert cleared.data["fuels"]["Benzina_self"]["price_history"] == []
    assert await disk_state(preserved).async_load() == other
    assert preserved.data == other


async def test_assist_guide_scripts_and_automation(hass, station_coordinators):
    query, automation, announce = [yaml.safe_load(example) for example in _assist_yaml_examples()]
    assert await async_setup_component(
        hass,
        "script",
        {"script": {"benzina_piu_economica_aperta": query, "annuncia_benzina": announce}},
    )
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    await hass.async_block_till_done()

    calls = []
    hass.services.async_register("tts", "speak", calls.append)
    result = await hass.services.async_call(
        "script", "benzina_piu_economica_aperta", blocking=True, return_response=True
    )
    assert "Stazione 123" in result["messaggio"]
    assert "1,650 euro al litro" in result["messaggio"]

    await hass.services.async_call("script", "annuncia_benzina", blocking=True)
    assert calls[0].data["message"] == result["messaggio"]
    for coordinator in station_coordinators.values():
        stale = deepcopy(coordinator.data)
        stale["fuels"]["Benzina_self"]["last_update"] = (
            dt_util.utcnow() - timedelta(days=8)
        ).isoformat()
        coordinator.async_set_updated_data(stale)
    result = await hass.services.async_call(
        "script", "benzina_piu_economica_aperta", blocking=True, return_response=True
    )
    assert result["messaggio"].startswith("Non ho trovato stazioni aperte")
