"""Capture README screenshots from a fresh Home Assistant container."""

from __future__ import annotations

import argparse
import importlib
import json
import re
import secrets
import shutil
import subprocess
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.request import urlopen

from scripts.readme_demo_fixture import FIXTURE_PORT, STATIONS

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "osservaprezzi_carburanti"
IMAGE = "ghcr.io/home-assistant/home-assistant:2026.12.2"
CONFIG = """\
homeassistant:
  name: Roma
  latitude: 41.87936
  longitude: 12.47648
  unit_system: metric
  time_zone: Europe/Rome
  country: IT
frontend:
config:
api:
lovelace:
map:
history:
recorder:
  purge_keep_days: 32
  commit_interval: 1
zone:
my:
readme_demo_fixture:
osservaprezzi_carburanti:
"""


def prepare_config(directory: Path, language: str) -> None:
    config = CONFIG.replace("  country: IT", f"  country: IT\n  language: {language}")
    (directory / "configuration.yaml").write_text(config, encoding="utf-8")
    storage = directory / ".storage"
    storage.mkdir()
    (storage / "onboarding").write_text(
        json.dumps(
            {
                "key": "onboarding",
                "version": 4,
                "minor_version": 1,
                "data": {"done": ["core_config"]},
            }
        ),
        encoding="utf-8",
    )
    components = directory / "custom_components"
    integration = components / DOMAIN
    shutil.copytree(
        ROOT / "custom_components" / DOMAIN,
        integration,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    fixture = components / "readme_demo_fixture"
    fixture.mkdir()
    shutil.copyfile(Path(__file__).with_name("readme_demo_fixture.py"), fixture / "__init__.py")
    (fixture / "manifest.json").write_text(
        json.dumps({"domain": fixture.name, "name": "README Demo Fixture", "version": "1.0.0"}),
        encoding="utf-8",
    )
    manifest = integration / "manifest.json"
    config_entry = json.loads(manifest.read_text())
    config_entry["dependencies"].append(fixture.name)
    manifest.write_text(json.dumps(config_entry), encoding="utf-8")
    # Redirect the copied integration's two upstream URLs. The checkout stays untouched.
    constants = integration / "const.py"
    source = constants.read_text().replace(
        "https://carburanti.mise.gov.it/ospzApi", f"http://127.0.0.1:{FIXTURE_PORT}"
    )
    source = source.replace(
        "https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv",
        f"http://127.0.0.1:{FIXTURE_PORT}/registry.csv",
    )
    constants.write_text(source, encoding="utf-8")


def docker(*args: str, timeout: int = 60) -> str:
    return subprocess.check_output(["docker", *args], text=True, timeout=timeout).strip()


@contextmanager
def home_assistant(image: str, config: Path) -> Iterator[str]:
    name = f"readme-screenshots-{secrets.token_hex(4)}"
    uid = f"{config.stat().st_uid}:{config.stat().st_gid}"
    try:
        # Use the caller's ownership so the disposable config can be removed normally.
        docker(
            "run",
            "--pull=never",
            "--detach",
            "--name",
            name,
            "--user",
            uid,
            "--env",
            "HOME=/config",
            "--publish",
            "127.0.0.1::8123",
            "--volume",
            f"{config}:/config",
            "--entrypoint",
            "python3",
            image,
            "-m",
            "homeassistant",
            "--config",
            "/config",
        )
        base = f"http://{docker('port', name, '8123/tcp')}"
        for _ in range(90):
            with (
                suppress(OSError),
                urlopen(f"{base}/api/onboarding", timeout=2) as response,  # noqa: S310
            ):
                if response.status == 200:
                    break
            time.sleep(2)
        else:
            raise RuntimeError("Home Assistant startup timed out")
        yield base
    except Exception:
        subprocess.run(["docker", "logs", "--tail", "60", name], check=False, timeout=15)
        raise
    finally:
        subprocess.run(["docker", "rm", "-f", name], check=False, capture_output=True, timeout=30)


def onboard(context: Any, base: str, language: str) -> None:
    client = f"{base}/"
    user = context.request.post(
        "/api/onboarding/users",
        data={
            "name": "Demo",
            "username": "demo",
            "password": secrets.token_urlsafe(),
            "client_id": client,
            "language": language,
        },
        fail_on_status_code=True,
    ).json()
    token = context.request.post(
        "/auth/token",
        form={"client_id": client, "code": user["auth_code"], "grant_type": "authorization_code"},
        fail_on_status_code=True,
    ).json()
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    for step in ("analytics", "integration"):
        context.request.post(
            f"/api/onboarding/{step}",
            data={"client_id": client, "redirect_uri": client},
            headers=headers,
            fail_on_status_code=True,
        )
    auth = {
        "hassUrl": base,
        "clientId": client,
        "expires": int(time.time() * 1000) + token["expires_in"] * 1000,
        **token,
    }
    context.add_init_script(
        f"""
        if (!localStorage.getItem('hassTokens')) {{
            localStorage.setItem('hassTokens', JSON.stringify({json.dumps(auth)}));
        }}
        localStorage.setItem('selectedLanguage', JSON.stringify({json.dumps(language)}));
        localStorage.setItem('dockedSidebar', JSON.stringify('always_hidden'));
        """
    )


def ws(page: Any, command: str, **fields: Any) -> Any:
    # Serialize in the browser and surface WS errors with their command name.
    result = page.locator("home-assistant").evaluate(
        "(app, message) => app.hass.callWS(message).then("
        "(r) => JSON.stringify(r), (e) => { throw new Error(`${message.type}: ${e && (e.message || e.code) || e}`); }"
        ")",
        {"type": command, **fields},
    )
    return json.loads(result) if isinstance(result, str) else result


def start_flow(page: Any, language: str, menu: dict[str, str]) -> None:
    # Playwright is provided by the uv invocation, not by the checked-out environment.
    from playwright.sync_api import TimeoutError as PlaywrightTimeout  # type: ignore[import-not-found]

    italian = language == "it"
    page.goto("/config/integrations/dashboard")
    for attempt in range(3):
        try:
            page.get_by_text(
                "Aggiungi integrazione" if italian else "Add integration", exact=True
            ).click()
            picker_search = page.locator("input").nth(1)
            picker_search.wait_for()
            picker_search.fill("Osservaprezzi Carburanti")
            page.get_by_text("Osservaprezzi Carburanti", exact=True).first.click(timeout=15000)
            break
        except PlaywrightTimeout:
            if attempt == 2:
                raise
            page.goto("/config/integrations/dashboard")
    page.get_by_role("button", name=menu["coordinates"], exact=True).first.wait_for()
    page.wait_for_timeout(800)


def close_dialog(page: Any) -> None:
    page.get_by_role("button", name=re.compile("^(Chiudi|Close)$")).first.click()
    page.wait_for_timeout(1200)


def dashboard(
    entities: dict[str, dict[str, Any]],
    language: str,
    states: dict[str, str],
) -> tuple[dict[str, Any], list[str]]:
    italian = language == "it"

    def label(it: str, en: str) -> str:
        return it if italian else en

    def entity(unique_id: str) -> str:
        return str(entities[unique_id]["entity_id"])

    stats = [entity(f"market_{kind}_gasolio") for kind in ("cheapest", "average")]
    ids = [row[0] for row in STATIONS]
    diesel = {
        station_id: next(
            str(entry["entity_id"])
            for unique_id, entry in entities.items()
            if unique_id.startswith(f"{station_id}_")
            and entry["translation_key"] == "fuel_price_diesel_self"
        )
        for station_id in ids
    }

    def price_text(value: float) -> str:
        text = f"{value:.3f}"
        return text.replace(".", ",") if italian else text

    ranking = sorted(
        (
            float(states.get(diesel[station_id], "0") or 0),
            name,
            states.get(entity(f"{station_id}_open_closed")) == "on",
        )
        for station_id, name, *_ in STATIONS
    )
    table_lines = [
        f"| {label('Stazione', 'Station')} | €/L | {label('Orario', 'Hours')} |",
        "| --- | ---: | --- |",
    ]
    for price, name, opened in ranking:
        badge = f"🟢 {label('Aperta', 'Open')}" if opened else f"⚪ {label('Chiusa', 'Closed')}"
        table_lines.append(f"| {name} | {price_text(price)} | {badge} |")
    table = "\n".join(table_lines)

    view = {
        "type": "sections",
        "title": label("Carburanti · Roma", "Fuel prices · Rome"),
        "path": "roma",
        "max_columns": 2,
        "dense_section_placement": True,
        "sections": [
            {
                "type": "grid",
                "cards": [
                    {
                        "type": "heading",
                        "heading": label("Riepilogo di mercato", "Market Summary"),
                        "icon": "mdi:gas-station",
                    },
                    {
                        "type": "tile",
                        "entity": stats[0],
                        "name": label("Gasolio più economico", "Cheapest diesel"),
                    },
                    {
                        "type": "tile",
                        "entity": stats[1],
                        "name": label("Prezzo medio gasolio", "Average diesel price"),
                    },
                    {
                        "type": "markdown",
                        "title": label("Classifica gasolio Self", "Self-service diesel ranking"),
                        "content": table,
                    },
                ],
            },
            {
                "type": "grid",
                "cards": [
                    {
                        "type": "heading",
                        "heading": label("Stazioni a Roma", "Stations in Rome"),
                        "icon": "mdi:map-marker",
                    },
                    {
                        "type": "map",
                        "entities": [entity(f"{i}_location") for i in ids],
                        "aspect_ratio": "2:1",
                        "hours_to_show": 0,
                    },
                ],
            },
            {
                "type": "grid",
                "column_span": 2,
                "cards": [
                    {
                        "type": "history-graph",
                        "title": label("Prezzi del gasolio · 30 giorni", "Diesel prices · 30 days"),
                        "hours_to_show": 720,
                        "entities": [
                            {"entity": diesel[station_id], "name": name}
                            for station_id, name, *_ in STATIONS
                        ],
                        "grid_options": {"columns": "full", "rows": 4},
                    },
                ],
            },
        ],
    }
    return {"views": [view]}, list(diesel.values())


def capture(page: Any, output: Path, language: str, theme: str = "dark") -> None:
    strings = json.loads(
        (ROOT / "custom_components" / DOMAIN / "translations" / f"{language}.json").read_text()
    )
    menu = strings["config"]["step"]["user"]["menu_options"]
    output.mkdir(parents=True, exist_ok=True)
    suffix = "-light" if theme == "light" else ""

    def shot_path(stem: str) -> Path:
        return output / f"{stem}{suffix}.png"

    submit = page.locator('ha-button[slot="primaryAction"]:visible')
    flow_dialog = page.locator("dialog:visible").last

    start_flow(page, language, menu)
    flow_dialog.screenshot(path=shot_path("setup-methods"))

    page.get_by_role("button", name=menu["coordinates"], exact=True).first.click()
    page.locator("ha-selector-location").first.wait_for()
    page.locator(".maplibregl-canvas, .leaflet-tile-loaded").first.wait_for()
    page.wait_for_timeout(1500)
    flow_dialog.screenshot(path=shot_path("map-picker"))
    close_dialog(page)

    start_flow(page, language, menu)
    page.get_by_role("button", name=menu["home"], exact=True).first.click()
    submit.last.click()
    page.get_by_text(f"ID {STATIONS[0][0]}", exact=False).first.wait_for()
    page.wait_for_timeout(1000)
    for station_id, *_ in STATIONS:
        box = page.get_by_role("checkbox", name=re.compile(f"ID {station_id}")).first
        box.wait_for()
        for _ in range(3):
            if box.is_checked():
                break
            box.focus()
            page.keyboard.press("Space")
            page.wait_for_timeout(500)
            if box.is_checked():
                break
            page.get_by_text(f"ID {station_id}", exact=False).first.click()
            page.wait_for_timeout(500)
        if not box.is_checked():
            raise RuntimeError(f"station {station_id} could not be selected")
    page.wait_for_timeout(800)
    flow_dialog.screenshot(path=shot_path("station-selection"))
    submit.last.click()
    confirm_title = strings["config"]["step"].get("confirm_stations", {}).get("title")
    if confirm_title:
        confirm_heading = page.get_by_text(confirm_title, exact=True)
        for _ in range(15):
            if confirm_heading.count():
                submit.last.click()
                break
            entries = ws(page, "config_entries/get")
            if any(entry["domain"] == DOMAIN for entry in entries):
                break
            page.wait_for_timeout(1000)
    for _ in range(30):
        page.wait_for_timeout(1000)
        entries = ws(page, "config_entries/get")
        if any(entry["domain"] == DOMAIN for entry in entries):
            break
    else:
        raise RuntimeError("the hub config entry was not created")
    # The frontend then offers the device-naming step; keep default names and leave.
    for station_id, name, *_ in STATIONS:
        field = page.get_by_placeholder(str(station_id), exact=True)
        if field.count():
            field.first.fill(name)
    finish = page.get_by_role(
        "button", name=re.compile("^(Salta e termina|Salva e termina|Skip|Save)$")
    )
    if finish.count():
        finish.first.click()
        page.wait_for_timeout(1500)

    page.goto(f"/config/integrations/integration/{DOMAIN}")
    page.get_by_text("Testaccio", exact=True).first.wait_for()
    page.wait_for_timeout(1500)
    page.screenshot(path=shot_path("hub-overview"))
    devices = ws(page, "config/device_registry/list")
    device = next(
        device for device in devices if [DOMAIN, str(STATIONS[0][0])] in device["identifiers"]
    )
    page.goto(f"/config/devices/device/{device['id']}")
    page.get_by_text("Self", exact=False).first.wait_for()
    page.wait_for_timeout(1500)
    page.screenshot(path=shot_path("station-device"))

    page.goto(f"/config/integrations/integration/{DOMAIN}")
    page.get_by_text("Testaccio", exact=True).first.wait_for()
    configure = re.compile("^(Configura|Configure)$")
    page.get_by_role("button", name=configure).first.click()
    page.get_by_text(strings["options"]["step"]["init"]["title"], exact=True).first.wait_for()
    page.wait_for_timeout(1200)
    page.locator("dialog:visible").last.screenshot(path=shot_path("hub-options"))

    entries = ws(page, "config/entity_registry/list")
    entities = {entry["unique_id"]: entry for entry in entries if entry["platform"] == DOMAIN}
    states = {state["entity_id"]: state["state"] for state in ws(page, "get_states")}
    config, entity_ids = dashboard(entities, language, states)
    # The legacy /lovelace URLs redirect to the home panel in recent versions;
    # a dedicated dashboard keeps a stable, path-based URL for the capture.
    ws(
        page,
        "lovelace/dashboards/create",
        url_path="carburanti-demo",
        title="Carburanti",
        icon="mdi:gas-station",
        show_in_sidebar=True,
        mode="storage",
    )
    ws(page, "lovelace/config/save", url_path="carburanti-demo", config=config)
    ws(
        page,
        "call_service",
        domain="readme_demo_fixture",
        service="seed_history",
        service_data={"entity_ids": entity_ids},
    )
    # Give the recorder time to commit the seeded history before the chart queries it.
    page.wait_for_timeout(5000)
    page.goto("/carburanti-demo/roma")
    page.locator("hui-history-graph-card canvas").first.wait_for()
    page.locator(".maplibregl-canvas, .leaflet-tile-loaded").first.wait_for()
    page.wait_for_timeout(2500)
    section_box = page.locator("hui-section").last.bounding_box()
    if section_box:
        page.screenshot(
            path=shot_path("fuel-dashboard"),
            clip={
                "x": 0,
                "y": 0,
                "width": 1200,
                "height": min(section_box["y"] + section_box["height"] + 24, 900),
            },
        )
    else:
        page.screenshot(path=shot_path("fuel-dashboard"))


def main() -> None:
    from tempfile import TemporaryDirectory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default=IMAGE)
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "images")
    parser.add_argument("--language", choices=("it", "en"), default="it")
    parser.add_argument("--theme", choices=("dark", "light"), default="dark")
    parser.add_argument("--chromium", help="Path to installed Chromium or Chrome")
    args = parser.parse_args()
    playwright = importlib.import_module("playwright.sync_api")
    docker("image", "inspect", args.image)
    with TemporaryDirectory(prefix="ha-readme-") as directory:
        config = Path(directory)
        prepare_config(config, args.language)
        with home_assistant(args.image, config) as base, playwright.sync_playwright() as session:
            browser = session.chromium.launch(executable_path=args.chromium)
            context = browser.new_context(
                base_url=base,
                viewport={"width": 1200, "height": 900},
                color_scheme=args.theme,
                locale="it-IT" if args.language == "it" else "en-GB",
                timezone_id="Europe/Rome",
                reduced_motion="reduce",
            )
            onboard(context, base, args.language)
            page = context.new_page()
            page.set_default_timeout(60000)
            try:
                capture(page, args.output, args.language, args.theme)
            except Exception:
                print(page.url, page.locator("body").aria_snapshot()[:8000])
                page.screenshot(path="/tmp/osserva-debug.png")
                raise
            finally:
                browser.close()


if __name__ == "__main__":
    main()
