"""Real Home Assistant regressions for coordinator cache handling."""

from __future__ import annotations

from types import MappingProxyType
from unittest.mock import AsyncMock, MagicMock

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant

from custom_components.osservaprezzi_carburanti.const import CONF_STATION_ID, DOMAIN
from custom_components.osservaprezzi_carburanti.coordinator import (
    CarburantiDataUpdateCoordinator,
)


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
    assert coordinator.last_refresh_from_cache is False

    coordinator._store.async_load = AsyncMock(return_value=_cached_payload(456))
    coordinator.data = None
    await coordinator.async_restore()

    assert coordinator.data is None
