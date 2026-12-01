from __future__ import annotations

import asyncio
from types import MappingProxyType, SimpleNamespace
from unittest.mock import Mock

from custom_components.osservaprezzi_carburanti.const import (
    CONF_STATION_ID,
    EVENT_PRICE_CHANGED,
    PriceDirection,
)
from custom_components.osservaprezzi_carburanti.event import async_setup_entry


def test_station_events_register_and_dispatch_by_subentry(monkeypatch) -> None:
    hass = SimpleNamespace(bus=Mock())
    subentries = [
        SimpleNamespace(subentry_id=f"subentry-{station_id}", data={CONF_STATION_ID: station_id})
        for station_id in ("123", "456")
    ]
    stations = {
        subentry.subentry_id: SimpleNamespace(
            coordinator=SimpleNamespace(hass=hass, subentry=subentry)
        )
        for subentry in subentries
    }
    entry = SimpleNamespace(runtime_data=SimpleNamespace(stations=stations))
    add_entities = Mock()
    asyncio.run(async_setup_entry(hass, entry, add_entities))

    assert add_entities.call_count == len(subentries)
    for call, subentry in zip(add_entities.call_args_list, subentries, strict=True):
        (entities,) = call.args
        (entity,) = entities
        assert call.kwargs == {"config_subentry_id": subentry.subentry_id}
        assert entity._attr_unique_id == f"{subentry.data[CONF_STATION_ID]}_price_changed"
        assert entity._attr_event_types == ["price_up", "price_down"]

    (entity,) = add_entities.call_args_list[0].args[0]
    trigger_event = Mock()
    write_state = Mock()
    on_remove = Mock()
    monkeypatch.setattr(entity, "_trigger_event", trigger_event)
    monkeypatch.setattr(entity, "async_write_ha_state", write_state)
    monkeypatch.setattr(entity, "async_on_remove", on_remove)
    asyncio.run(entity.async_added_to_hass())
    event_name, listener = hass.bus.async_listen.call_args.args
    assert event_name == EVENT_PRICE_CHANGED
    on_remove.assert_called_once_with(hass.bus.async_listen.return_value)

    listener(SimpleNamespace(data={"subentry_id": subentries[1].subentry_id}))
    trigger_event.assert_not_called()
    write_state.assert_not_called()

    public_attributes = {
        "station_id": "123",
        "station_name": "Station",
        "fuel": "blue diesel",
        "fuel_key": "blue diesel_servito",
        "fuel_name": "Blue Diesel",
        "service_mode": "served",
        "old_price": 1.7,
        "new_price": 1.8,
        "delta": 0.1,
        "unit": "€/L",
    }
    for direction, event_type in (
        (PriceDirection.UP, "price_up"),
        (PriceDirection.DOWN, "price_down"),
    ):
        payload = {
            **public_attributes,
            "subentry_id": subentries[0].subentry_id,
            "direction": direction,
            "is_self": False,
        }
        listener(SimpleNamespace(data=MappingProxyType(payload)))
        trigger_event.assert_called_once_with(event_type, public_attributes)
        assert isinstance(trigger_event.call_args.args[1], dict)
        write_state.assert_called_once_with()
        trigger_event.reset_mock()
        write_state.reset_mock()

    listener(SimpleNamespace(data={"subentry_id": subentries[0].subentry_id, "fuel": "GPL"}))
    trigger_event.assert_called_once_with("price_down", {"fuel": "GPL"})
