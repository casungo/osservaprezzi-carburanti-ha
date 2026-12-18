"""Tests for runtime domain data and validated station handoff cache."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from custom_components.osservaprezzi_carburanti import runtime

if TYPE_CHECKING:
    from custom_components.osservaprezzi_carburanti.models import StationPayload


def _payload(station_id: str) -> StationPayload:
    return cast(
        "StationPayload",
        {
            "id": station_id,
            "name": f"Station {station_id}",
            "fuels": [],
            "services": [],
            "orariapertura": [],
        },
    )


def test_get_domain_data_initializes_missing_hass_data() -> None:
    hass = SimpleNamespace(data=None)
    domain_data = runtime.get_domain_data(cast("Any", hass))
    assert runtime.get_domain_data(cast("Any", hass)) is domain_data


def test_cache_and_take_validated_station_handles_ttl_and_expiry(monkeypatch) -> None:
    now = 1000.0
    monkeypatch.setattr(runtime, "monotonic", lambda: now)

    async def exercise() -> None:
        nonlocal now
        hass = SimpleNamespace(data={})
        scheduled: list[tuple[float, Any]] = []
        loop = asyncio.get_running_loop()

        def fake_call_later(delay: float, callback: Any) -> Any:
            scheduled.append((delay, callback))
            return SimpleNamespace(cancel=lambda: None)

        monkeypatch.setattr(loop, "call_later", fake_call_later)

        # Already expired validation is not cached.
        runtime.cache_validated_station(
            cast("Any", hass), "expired", _payload("expired"), now - runtime.VALIDATED_STATION_TTL
        )
        assert runtime.get_domain_data(cast("Any", hass)).validated_stations == {}
        assert scheduled == []

        # Fresh validation is cached and returned once.
        first = _payload("100")
        runtime.cache_validated_station(cast("Any", hass), "100", first, now)
        assert len(scheduled) == 1
        assert runtime.take_validated_station(cast("Any", hass), "100") is first
        assert runtime.take_validated_station(cast("Any", hass), "100") is None

        # Replacing a cached record prevents the old timer from evicting the new record.
        second = _payload("200")
        third = _payload("200")
        runtime.cache_validated_station(cast("Any", hass), "200", second, now)
        _, expire_second = scheduled[-1]
        runtime.cache_validated_station(cast("Any", hass), "200", third, now + 1)
        _, expire_third = scheduled[-1]

        expire_second()
        assert "200" in runtime.get_domain_data(cast("Any", hass)).validated_stations
        expire_third()
        assert "200" not in runtime.get_domain_data(cast("Any", hass)).validated_stations

        # Taking a record whose TTL elapsed returns None.
        fourth = _payload("300")
        runtime.cache_validated_station(cast("Any", hass), "300", fourth, now)
        now += runtime.VALIDATED_STATION_TTL + 1
        assert runtime.take_validated_station(cast("Any", hass), "300") is None

    asyncio.run(exercise())
