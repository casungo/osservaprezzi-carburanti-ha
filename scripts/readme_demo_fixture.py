"""Supply demo MIMIT responses and recorder history inside the screenshot container."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

STATIONS = (
    (90001, "Testaccio", "Via Marmorata", 41.87936, 12.47648, 1.649, True),
    (90002, "Ostiense", "Via Ostiense", 41.86486, 12.47916, 1.679, False),
    (90003, "Trastevere", "Viale Trastevere", 41.88304, 12.47014, 1.709, True),
)
FIXTURE_PORT = 18223


def _registry(now: datetime) -> str:
    lines = [
        f"Estrazione del {now.date().isoformat()}",
        "idImpianto|Gestore|Bandiera|Tipo Impianto|Nome Impianto|Indirizzo|Comune|Provincia|Latitudine|Longitudine",
    ]
    lines.extend(
        f"{station_id}|Rete Demo|Rete Demo|Stradale|{name}|{street}|ROMA|RM|{lat}|{lon}"
        for station_id, name, street, lat, lon, _, _ in STATIONS
    )
    return "\n".join(lines)


def _station_payloads(now: datetime) -> dict[str, dict[str, Any]]:
    stamp = now.isoformat()
    # The closed station keeps valid continuous hours that start after the capture,
    # so its open/closed badge shows "closed" whenever the screenshots are taken.
    opens = (now + timedelta(hours=1)).strftime("%H:%M")
    closes = (now + timedelta(hours=2)).strftime("%H:%M")

    def opening_hours(is_open: bool) -> list[dict[str, Any]]:
        return [
            {
                "giornoSettimanaId": day,
                "flagH24": is_open,
                "flagChiusura": False,
                "flagNonComunicato": False,
                "flagOrarioContinuato": not is_open,
                "oraAperturaOrarioContinuato": None if is_open else opens,
                "oraChiusuraOrarioContinuato": None if is_open else closes,
                "flagSelf": True,
            }
            for day in range(1, 9)
        ]

    return {
        str(station_id): {
            "id": station_id,
            "name": name,
            "address": f"{street}, Roma (RM)",
            "brand": "Rete Demo",
            "company": "Rete Demo",
            "fuels": [
                {
                    "fuelId": fuel_id,
                    "serviceAreaId": station_id,
                    "price": price,
                    "name": fuel,
                    "isSelf": True,
                    "insertDate": stamp,
                    "validityDate": stamp,
                }
                for fuel_id, fuel, price in ((1, "Benzina", diesel + 0.06), (2, "Gasolio", diesel))
            ],
            "orariapertura": opening_hours(is_open),
        }
        for station_id, name, street, _, _, diesel, is_open in STATIONS
    }


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Start a loopback-only fixture server in the disposable HA container."""
    from aiohttp import web

    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
    from homeassistant.util import dt as dt_util

    now = dt_util.now()
    payloads = _station_payloads(now)

    async def registry(_request: web.Request) -> web.Response:
        return web.Response(text=_registry(now))

    async def station(request: web.Request) -> web.Response:
        payload = payloads.get(request.match_info["station_id"])
        if payload is None:
            raise web.HTTPNotFound
        return web.json_response(payload)

    server = web.Application()
    server.router.add_get("/registry.csv", registry)
    server.router.add_get("/registry/servicearea/{station_id}", station)
    runner = web.AppRunner(server)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", FIXTURE_PORT).start()

    async def stop(_event: object) -> None:
        await runner.cleanup()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)

    async def seed_history(call: ServiceCall) -> None:
        offsets = (37, 46, 39, 62, 56, 49, 53, 38, 42, 33, 40, 25, 30, 18, 30)
        for entity_id in call.data["entity_ids"]:
            state = hass.states.get(entity_id)
            assert state is not None
            for index, cents in enumerate(offsets):
                timestamp = (dt_util.utcnow() - timedelta(days=29 - index * 2)).timestamp()
                hass.states.async_set(
                    entity_id,
                    f"{float(state.state) + cents / 1000:.3f}",
                    state.attributes,
                    force_update=True,
                    timestamp=timestamp,
                )
            hass.states.async_set(
                entity_id, state.state, state.attributes, force_update=True, timestamp=time.time()
            )

    hass.services.async_register("readme_demo_fixture", "seed_history", seed_history)
    return True
