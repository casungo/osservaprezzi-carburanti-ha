"""Home Assistant contracts for station price change events."""

from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.osservaprezzi_carburanti.const import (
    DOMAIN,
    EVENT_CHEAPEST_CHANGED,
    EVENT_PRICE_CHANGED,
)
from custom_components.osservaprezzi_carburanti.csv_manager import CSVStationManager
from tests.ha.test_hub import hub
from tests.ha.test_init import _station_payload


async def test_station_price_change_event_and_unload(hass, monkeypatch) -> None:
    prices = {"123": 1.7, "456": 1.8}

    def station_payload(hass, station_id):
        payload = _station_payload(station_id)
        payload["fuels"][0]["name"] = "blue diesel"
        payload["fuels"][0]["price"] = prices[str(station_id)]
        payload["fuels"][0]["insertDate"] = dt_util.utcnow().isoformat()
        return payload

    fetch = AsyncMock(side_effect=station_payload)
    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data",
        fetch,
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    listener_count = hass.bus.async_listeners().get(EVENT_PRICE_CHANGED, 0)
    entry = hub(*prices)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.bus.async_listeners()[EVENT_PRICE_CHANGED] == listener_count + 2

    registry = er.async_get(hass)
    entities = {}
    for subentry in entry.subentries.values():
        station_id = subentry.unique_id
        entity_id = registry.async_get_entity_id("event", DOMAIN, f"{station_id}_price_changed")
        assert entity_id is not None
        assert registry.async_get(entity_id).config_subentry_id == subentry.subentry_id
        assert hass.states.get(entity_id).attributes["event_types"] == ["price_up", "price_down"]
        entities[station_id] = entity_id

    other_state = hass.states.get(entities["456"])
    station = next(item for item in entry.subentries.values() if item.unique_id == "123")
    coordinator = entry.runtime_data.stations[station.subentry_id].coordinator
    events = []
    unsubscribe = hass.bus.async_listen(EVENT_PRICE_CHANGED, events.append)
    for old_price, new_price, event_type in ((1.7, 1.6, "price_down"), (1.6, 1.75, "price_up")):
        previous_state = hass.states.get(entities["123"])
        prices["123"] = new_price
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert len(events) == 1
        payload = events.pop().data
        assert payload["service_mode"] == "self"
        assert "is_self" not in payload

        state = hass.states.get(entities["123"])
        assert dt_util.parse_datetime(state.state) is not None
        assert state.state != previous_state.state
        assert state.attributes["event_type"] == event_type
        expected_attributes = {
            "station_id": "123",
            "station_name": "UNION - BORGHESANO LUCCHESE",
            "fuel": "blue diesel",
            "fuel_key": "blue diesel_self",
            "fuel_name": "Blue Diesel",
            "service_mode": "self",
            "old_price": old_price,
            "new_price": new_price,
            "delta": round(new_price - old_price, 3),
            "is_30d_low": event_type == "price_down",
            "vs_avg_30d_pct": 0.0,
            "unit": "€/L",
        }
        assert {key: state.attributes[key] for key in expected_attributes} == expected_attributes
        assert {key: payload[key] for key in expected_attributes} == expected_attributes
        assert {"subentry_id", "is_self", "direction"}.isdisjoint(state.attributes)
        assert hass.states.get(entities["456"]) == other_state

    # A coordinator outage toggles availability without replacing the last event.
    last_event = hass.states.get(entities["123"])
    fetch.side_effect = UpdateFailed("Station temporarily unavailable")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entities["123"]).state == STATE_UNAVAILABLE
    assert not events

    fetch.side_effect = station_payload
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entities["123"]).state == last_event.state
    assert not events

    # A price change in the first recovered payload must still be published.
    fetch.side_effect = UpdateFailed("Station temporarily unavailable")
    await coordinator.async_refresh()
    prices["123"] = 1.5
    fetch.side_effect = station_payload
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    recovered = hass.states.get(entities["123"])
    assert recovered.state != last_event.state
    assert recovered.attributes["event_type"] == "price_down"
    assert recovered.attributes["new_price"] == 1.5
    assert len(events) == 1

    unsubscribe()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.bus.async_listeners().get(EVENT_PRICE_CHANGED, 0) == listener_count


async def test_market_summary_emits_when_the_cheapest_station_changes(hass, monkeypatch):
    prices = {"123": 1.65, "456": 1.75}

    async def station_payload(hass, station_id):
        payload = _station_payload(station_id)
        payload["nomeImpianto"] = f"Stazione {station_id}"
        payload["fuels"][0]["price"] = prices[station_id]
        payload["fuels"][0]["insertDate"] = dt_util.utcnow().isoformat()
        return payload

    monkeypatch.setattr(
        "custom_components.osservaprezzi_carburanti.coordinator.fetch_station_data", station_payload
    )
    monkeypatch.setattr(CSVStationManager, "is_data_available", lambda self, station_id=None: True)
    monkeypatch.setattr(CSVStationManager, "get_station_by_id", lambda self, station_id: {})
    events = []
    hass.bus.async_listen(EVENT_CHEAPEST_CHANGED, events.append)
    entry = hub(*prices)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not events

    stations = {station.station_id: station for station in entry.runtime_data.stations.values()}
    prices["123"] = 1.70
    await stations["123"].coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not events

    prices["456"] = 1.60
    await stations["456"].coordinator.async_refresh()
    await hass.async_block_till_done()
    (event,) = events
    assert event.data == {
        "fuel": "benzina",
        "unit": "€/L",
        "old_station_id": "123",
        "old_station_name": "Stazione 123",
        "old_price": 1.70,
        "new_station_id": "456",
        "new_station_name": "Stazione 456",
        "new_price": 1.60,
    }
