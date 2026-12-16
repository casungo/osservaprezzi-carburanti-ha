from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import voluptuous as vol
import yaml
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.automation.config import (
    AUTOMATION_BLUEPRINT_SCHEMA,
    async_validate_config_item,
)
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.core import State, SupportsResponse, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.condition import async_from_config
from homeassistant.helpers.entity import DATA_ENTITY_SOURCE
from homeassistant.helpers.script import Script
from homeassistant.helpers.selector import selector
from homeassistant.helpers.service import async_prepare_call_from_config
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml

from custom_components.osservaprezzi_carburanti.services import (
    _COMPARE_STATIONS_SCHEMA,
    _SEARCH_REGISTRY_SCHEMA,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BLUEPRINT_DIR = REPO_ROOT / "blueprints/automation/osservaprezzi_carburanti"
COMPONENT_DIR = REPO_ROOT / "custom_components/osservaprezzi_carburanti"
DOMAIN = "osservaprezzi_carburanti"


@dataclass(frozen=True)
class InputReference:
    name: str


class BlueprintLoader(yaml.SafeLoader):
    """Preserve Home Assistant input references while loading YAML safely."""


def _construct_input(loader: yaml.SafeLoader, node: yaml.Node) -> InputReference:
    assert isinstance(node, yaml.ScalarNode)
    return InputReference(loader.construct_scalar(node))


BlueprintLoader.add_constructor("!input", _construct_input)


def _walk(value: Any) -> Any:
    """Visit nested mappings, keys, and sequences."""
    yield value
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk(key)
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def test_service_number_selectors() -> None:
    services = yaml.safe_load((COMPONENT_DIR / "services.yaml").read_text(encoding="utf-8"))
    quantity = selector(services["compare_stations"]["fields"]["quantity"]["selector"])
    assert quantity.config["step"] == "any"
    assert quantity(12.5) == 12.5

    radius = selector(services["search_registry"]["fields"]["radius_km"]["selector"])
    assert radius.config["min"] == 0.1
    assert radius.config["max"] == 200
    assert radius.config["step"] == 0.1
    assert radius.config["unit_of_measurement"] == "km"


@pytest.mark.parametrize(("radius", "expected"), [("0.1", 0.1), ("200", 200.0)])
def test_search_registry_schema_accepts_radius(radius: str, expected: float) -> None:
    validated = _SEARCH_REGISTRY_SCHEMA({"radius_km": radius})
    assert validated["radius_km"] == expected


@pytest.mark.parametrize("radius", [0, 200.1])
def test_search_registry_schema_rejects_radius(radius: float) -> None:
    with pytest.raises(vol.Invalid, match="radius_km"):
        _SEARCH_REGISTRY_SCHEMA({"radius_km": radius})


def test_search_registry_schema_preserves_omitted_radius() -> None:
    location = {"latitude": 41.9, "longitude": 12.5, "radius": 500}
    validated = _SEARCH_REGISTRY_SCHEMA({"location": location})
    assert "radius_km" not in validated
    assert validated["location"] == location


def test_blueprints_are_consistent() -> None:
    paths = sorted(path for path in BLUEPRINT_DIR.rglob("*") if path.suffix in {".yaml", ".yml"})
    assert paths, "No automation blueprints found"
    services = yaml.safe_load((COMPONENT_DIR / "services.yaml").read_text(encoding="utf-8"))
    constants = ast.parse((COMPONENT_DIR / "const.py").read_text(encoding="utf-8"))
    events = {
        node.value.value
        for node in constants.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id.startswith("EVENT_")
            for target in node.targets
        )
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }

    for path in paths:
        blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
        assert isinstance(blueprint, dict), path
        metadata = blueprint.get("blueprint")
        assert isinstance(metadata, dict), path
        assert metadata.get("domain") == "automation", path
        for field in ("name", "description"):
            assert isinstance(metadata.get(field), str), (path, field)
            assert metadata[field].strip(), (path, field)
        for field in ("triggers", "conditions", "actions"):
            assert isinstance(blueprint[field], list), (path, field)
        assert all(
            "trigger" in trigger and "platform" not in trigger for trigger in blueprint["triggers"]
        )
        assert metadata["source_url"] == (
            "https://github.com/casungo/osservaprezzi-carburanti-ha/blob/master/"
            + path.relative_to(REPO_ROOT).as_posix()
        )
        inputs = Blueprint(load_yaml(str(path)), schema=AUTOMATION_BLUEPRINT_SCHEMA).inputs
        for input_config in inputs.values():
            assert input_config["name"].strip(), path
            selector(input_config["selector"])

        for item in _walk(blueprint):
            if isinstance(item, InputReference):
                assert item.name in inputs, (path, item.name)
            if not isinstance(item, dict):
                continue
            ui_selector = item.get("selector", {})
            if "entity" in ui_selector:
                assert "filter" in ui_selector["entity"], (path, ui_selector)
                assert "domain" not in ui_selector["entity"], (path, ui_selector)
            for key in ("action", "service"):
                service = item.get(key)
                if isinstance(service, str) and service.startswith(f"{DOMAIN}."):
                    service_name = service.removeprefix(f"{DOMAIN}.")
                    assert service_name in services, (path, service)
                    service_data = item.get("data", {})
                    if isinstance(service_data, str):
                        continue
                    assert isinstance(service_data, dict), (path, service)
                    unknown_fields = (
                        service_data.keys() - services[service_name].get("fields", {}).keys()
                    )
                    assert not unknown_fields, (path, service, unknown_fields)
            event_type = item.get("event_type")
            if isinstance(event_type, str) and event_type.startswith(f"{DOMAIN}_"):
                assert event_type in events, (path, event_type)


@pytest.mark.parametrize(("unit", "expected"), [("€/kg", "€/kg"), ("€/L", "€/L"), (None, "€/L")])
async def test_notification_messages_render_price_units(hass, language, unit, expected) -> None:
    price_unit = {"unit": unit} if unit is not None else {}
    cases = (
        (
            "cheapest_station_digest.yaml",
            {
                "top_n": 5,
                "quantity": 0,
                "response": {
                    "ranking": [
                        {
                            "station_name": "Station",
                            "service_mode": "self",
                            "price": 1.6,
                            **price_unit,
                        },
                        {
                            "station_name": "Other station",
                            "fuel_name": "Blue Diesel",
                            "service_mode": "served",
                            "price": 1.7,
                        },
                    ]
                },
            },
            (
                f"Station (Self): 1.600 {expected}",
                "Other station — Blue Diesel (Served): 1.700 €/L",
            ),
        ),
        (
            "fuel_price_drop_alert.yaml",
            {
                "trigger": {
                    "event": {
                        "data": {
                            "station_name": "Station",
                            "fuel": "Metano",
                            "old_price": 1.8,
                            "new_price": 1.6,
                            "delta": -0.2,
                            **price_unit,
                        }
                    }
                }
            },
            ("Station: Metano (Served)", f"1.800 → 1.600 {expected}", f"(-0.200 {expected})"),
        ),
    )
    for filename, variables, expected_fragments in cases:
        path = _blueprint_path(filename, language)
        blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
        message = next(
            action["variables"]["default_message"]
            for action in blueprint["actions"]
            if "default_message" in action.get("variables", {})
        )
        rendered = Template(message, hass).async_render(variables)
        for fragment in expected_fragments:
            assert _localized_service_mode(fragment, language) in rendered


def _localized_service_mode(message: str, language: str) -> str:
    if language == "it":
        return message.replace("Self", "Self-service").replace("Served", "Servito")
    return message


def _blueprint_path(filename: str, language: str) -> Path:
    return BLUEPRINT_DIR / filename if language == "it" else BLUEPRINT_DIR / "en" / filename


@pytest.fixture(params=["it", "en"])
def language(request) -> str:
    return request.param


def _substitute_blueprint(
    filename: str, inputs: dict[str, Any], language: str = "it"
) -> dict[str, Any]:
    blueprint = Blueprint(
        load_yaml(str(_blueprint_path(filename, language))), schema=AUTOMATION_BLUEPRINT_SCHEMA
    )
    instance = BlueprintInputs(
        blueprint, {"use_blueprint": {"input": {"notify_action": [], **inputs}}}
    )
    instance.validate()
    return instance.async_substitute()


def test_digest_input_selectors() -> None:
    inputs = load_yaml(str(BLUEPRINT_DIR / "cheapest_station_digest.yaml"))["blueprint"]["input"]
    assert inputs["zone"]["selector"] == {"entity": {"filter": {"domain": "zone"}}}
    assert inputs["location"]["selector"] == {"location": {"radius": False}}
    assert inputs["quantity"]["selector"]["number"]["step"] == "any"
    assert inputs["target_stations"]["selector"] == {
        "target": {"device": {"integration": DOMAIN}, "entity": {"integration": DOMAIN}}
    }


@pytest.mark.parametrize(
    ("inputs", "expected_target"),
    [
        ({}, {}),
        ({"target_stations": {"device_id": ["station_device"]}}, {"device_id": ["station_device"]}),
        ({"target_stations": {"entity_id": ["sensor.station"]}}, {"entity_id": ["sensor.station"]}),
    ],
)
async def test_digest_passes_optional_station_target(hass, inputs, expected_target) -> None:
    actions = _substitute_blueprint("cheapest_station_digest.yaml", inputs)["actions"]
    call = async_prepare_call_from_config(
        hass, actions[1], variables=actions[0]["variables"], validate_config=True
    )
    assert call["target"] == expected_target


@pytest.mark.parametrize(
    ("origin_inputs", "expected_origin"),
    [
        ({}, {}),
        ({"zone": "zone.home"}, {"zone": "zone.home"}),
        (
            {"location": {"latitude": 41.9, "longitude": 12.5}},
            {"location": {"latitude": 41.9, "longitude": 12.5}},
        ),
        (
            {"zone": "zone.home", "location": {"latitude": 41.9, "longitude": 12.5}},
            {"zone": "zone.home"},
        ),
        ({"location": {"latitude": 41.9}}, {}),
    ],
)
async def test_digest_passes_optional_origin_and_renders_totals(
    hass, language, origin_inputs, expected_origin
) -> None:
    actions = _substitute_blueprint(
        "cheapest_station_digest.yaml",
        {
            "quantity": 12.5,
            "sort_by": "distance",
            "exclude_stale": True,
            **origin_inputs,
        },
        language,
    )["actions"]
    variables = actions[0]["variables"]
    call = async_prepare_call_from_config(
        hass, actions[1], variables=variables, validate_config=True
    )
    assert _COMPARE_STATIONS_SCHEMA(call["service_data"]) == {
        "fuel_type": "",
        "service_mode": "any",
        "only_open": False,
        "exclude_stale": True,
        "exclude_suspect": False,
        "round_trip": True,
        "use_vehicle_profile": False,
        "quantity": 12.5,
        "sort_by": "distance",
        **expected_origin,
    }

    message = Template(actions[2]["variables"]["default_message"], hass)
    row = {
        "station_name": "First station",
        "service_mode": "served",
        "price": 1.6,
        "unit": "€/L",
        "estimated_total_eur": 20.0,
        "savings_eur": 4.0,
    }
    first_row = {**row, **({"distance_km": 2.5} if expected_origin else {})}
    second_row = {**row, "station_name": "Second station"}
    rendered = message.async_render(
        {
            **variables,
            "top_n": 2,
            "response": {"ranking": [first_row, second_row, row]},
        }
    )
    rows = rendered.splitlines()
    assert len(rows) == 2
    first, second = rows
    assert first.startswith("1. First station")
    assert second.startswith("2. Second station")
    if expected_origin:
        assert "2.5 km" in first
    else:
        assert " km" not in first
    assert " km" not in second
    for line in rows:
        assert "€/L" in line
        assert ("totale stimato €20.00" if language == "it" else "estimated total €20.00") in line
        assert ("risparmio €4.00" if language == "it" else "savings €4.00") in line


@pytest.mark.parametrize(
    ("target_price", "new_price", "delta", "expected"),
    [
        (1.7, 1.6, -0.01, True),
        (1.7, 1.7, -0.5, False),
        (0, 1.6, -0.5, False),
    ],
)
async def test_price_drop_alert_can_disable_minimum_drop(
    hass, target_price, new_price, delta, expected
) -> None:
    path = BLUEPRINT_DIR / "fuel_price_drop_alert.yaml"
    blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
    assert blueprint["blueprint"]["input"]["minimum_drop"]["selector"]["number"]["min"] == 0
    condition = Template(blueprint["conditions"][0]["value_template"], hass)
    event = {
        "direction": "down",
        "service_mode": "self",
        "new_price": new_price,
        "delta": delta,
    }
    assert (
        condition.async_render(
            {
                "trigger": {"event": {"data": event}},
                "fuel": "",
                "station_id": "",
                "service_mode": "any",
                "target_price": target_price,
                "minimum_drop": 0,
            }
        )
        is expected
    )


@pytest.mark.parametrize(
    ("station_id", "event_mode", "expected"),
    [
        (" 123 ", {"service_mode": "served"}, True),
        ("123", {"service_mode": "self"}, False),
        ("124", {"service_mode": "served"}, False),
        ("", {}, True),
    ],
)
async def test_price_drop_alert_filters_station_and_service_mode(
    hass, station_id, event_mode, expected
) -> None:
    path = BLUEPRINT_DIR / "fuel_price_drop_alert.yaml"
    blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
    condition = Template(blueprint["conditions"][0]["value_template"], hass)
    event = {
        "station_id": 123,
        "direction": "down",
        "fuel": "Metano",
        "new_price": 1.6,
        "delta": -0.03,
        **event_mode,
    }
    assert (
        condition.async_render(
            {
                "trigger": {"event": {"data": event}},
                "fuel": "Metano",
                "station_id": station_id,
                "service_mode": "served",
                "target_price": 0,
                "minimum_drop": 0.02,
            }
        )
        is expected
    )


@pytest.mark.parametrize(
    ("fuel", "fuel_name", "expected_match"),
    [
        (" blue DIESEL ", {"fuel_name": "Blue Diesel"}, True),
        (" BLU DIESEL ", {"fuel_name": "Blue Diesel"}, True),
        ("Gasolio", {"fuel_name": "Blue Diesel"}, False),
        ("Blu Diesel", {}, True),
        ("Blue Diesel", {}, False),
    ],
)
async def test_price_drop_alert_matches_and_displays_fuel(
    hass, language, fuel, fuel_name, expected_match
) -> None:
    path = _blueprint_path("fuel_price_drop_alert.yaml", language)
    blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
    event = {
        "station_name": "Station",
        "direction": "down",
        "fuel": "Blu Diesel",
        "service_mode": "self",
        "old_price": 1.8,
        "new_price": 1.6,
        "delta": -0.2,
        **fuel_name,
    }
    variables = {
        "trigger": {"event": {"data": event}},
        "fuel": fuel,
        "station_id": "",
        "service_mode": "any",
        "target_price": 0,
        "minimum_drop": 0.02,
    }
    condition = Template(blueprint["conditions"][0]["value_template"], hass)
    message = Template(blueprint["actions"][0]["variables"]["default_message"], hass)
    assert condition.async_render(variables) is expected_match
    display_fuel = event.get("fuel_name", event["fuel"])
    assert _localized_service_mode(
        f"Station: {display_fuel} (Self)", language
    ) in message.async_render(variables)


@pytest.mark.parametrize(
    ("price_state", "attributes", "expected"),
    [
        (
            "1.6",
            {
                "friendly_name": "Cheapest Metano",
                "unit_of_measurement": "€/kg",
                "station_name": "Station",
                "brand": "Brand",
                "service_mode": "self",
            },
            "Cheapest Metano: 1.600 €/kg (Station, Brand, Self).",
        ),
        ("1.6", {"brand": "Brand", "station_name": None}, "market summary: 1.600 (Brand)."),
        ("1.6", {}, "market summary: 1.600."),
        ("unavailable", {}, "market summary: unavailable."),
    ],
)
async def test_market_summary_price_alert(
    hass, language, price_state, attributes, expected
) -> None:
    path = _blueprint_path("market_summary_price_alert.yaml", language)
    blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
    assert blueprint["triggers"] == [
        {
            "trigger": "numeric_state",
            "entity_id": InputReference("summary_sensor"),
            "below": InputReference("target_price"),
        }
    ]
    assert blueprint["actions"][-1]["default"] == InputReference("notify_action")
    message = Template(blueprint["actions"][0]["variables"]["default_message"], hass)
    state = State("sensor.market_summary", price_state, attributes)
    if language == "it":
        expected = expected.replace(": unavailable.", ": non disponibile.")
    assert message.async_render({"trigger": {"to_state": state}}) == _localized_service_mode(
        expected, language
    )


PRICE_EVENT_ENTITY = "event.station_price_changed"
STATION_ALERT = "station_price_change_alert.yaml"


def test_station_alert_blueprint_inputs() -> None:
    notify_action = [{"action": "notify.test", "data": {"message": "{{ message }}"}}]
    raw = load_yaml(str(BLUEPRINT_DIR / STATION_ALERT))
    inputs = raw["blueprint"]["input"]
    assert inputs["price_event_entity"]["selector"] == {
        "entity": {"filter": {"domain": "event", "integration": DOMAIN}}
    }
    config = _substitute_blueprint(
        STATION_ALERT, {"price_event_entity": PRICE_EVENT_ENTITY, "notify_action": notify_action}
    )
    assert config["triggers"] == [
        {
            "trigger": "state",
            "entity_id": PRICE_EVENT_ENTITY,
            "not_to": ["unknown", "unavailable"],
        }
    ]
    assert config["variables"] == {
        "event_types": ["price_down"],
        "fuel": "",
        "service_mode": "any",
        "target_price": 0,
        "minimum_change": 0,
        "quiet_hours_start": "00:00:00",
        "quiet_hours_end": "00:00:00",
        "cooldown_minutes": 0,
    }
    assert config["actions"][-1]["default"] == notify_action
    assert config["mode"] == "queued"


@pytest.mark.parametrize(
    ("inputs", "attributes", "expected"),
    [
        ({}, {}, True),
        ({}, {"event_type": "price_up"}, False),
        ({"event_types": ["price_up"]}, {"event_type": "price_up"}, True),
        ({"event_types": ["price_up"]}, {}, False),
        ({"event_types": ["price_down", "price_up"]}, {"event_type": "price_up"}, True),
        ({"event_types": ["price_down", "price_up"]}, {}, True),
        ({"event_types": []}, {}, False),
        ({}, {"event_type": None}, False),
        ({"fuel": " blu DIESEL "}, {}, True),
        ({"fuel": " blue DIESEL "}, {}, True),
        ({"fuel": "Gasolio"}, {}, False),
        ({"service_mode": "self"}, {}, True),
        ({"service_mode": "served"}, {}, False),
        ({"target_price": 1.7}, {}, True),
        ({"target_price": 1.6}, {}, False),
        ({"event_types": ["price_up"], "target_price": 1.5}, {"event_type": "price_up"}, True),
        ({"event_types": ["price_up"], "target_price": 1.6}, {"event_type": "price_up"}, False),
        ({"minimum_change": 0.03}, {}, True),
        ({"minimum_change": 0.031}, {}, False),
        (
            {"minimum_change": 0.03, "event_types": ["price_up"]},
            {"event_type": "price_up", "delta": 0.03},
            True,
        ),
        ({"target_price": 1.5, "minimum_change": 0.03}, {}, True),
        ({"target_price": 1.7, "minimum_change": 0.031}, {}, True),
        ({"target_price": 1.5, "minimum_change": 0.031}, {}, False),
    ],
)
async def test_station_alert_matches_price_changes(hass, inputs, attributes, expected) -> None:
    config = _substitute_blueprint(
        STATION_ALERT, {"price_event_entity": PRICE_EVENT_ENTITY, **inputs}
    )
    state = State(
        PRICE_EVENT_ENTITY,
        "2026-11-30T12:00:00+00:00",
        {
            "event_type": "price_down",
            "fuel": "Blu Diesel",
            "fuel_name": "Blue Diesel",
            "service_mode": "self",
            "new_price": 1.6,
            "delta": -0.03,
            **attributes,
        },
    )
    condition = Template(config["conditions"][0]["value_template"], hass)
    previous = State(PRICE_EVENT_ENTITY, "unknown")
    trigger = {"from_state": previous, "to_state": state}
    assert condition.async_render({**config["variables"], "trigger": trigger}) is expected


@pytest.mark.parametrize(
    ("previous", "timestamp", "expected"),
    [
        (None, "2026-11-30T11:59:00.000+00:00", False),
        ("unavailable", "2026-11-30T11:59:00.000+00:00", False),
        ("unavailable", "2026-11-30T12:01:00.000+00:00", True),
        ("unknown", "2026-11-30T12:01:00.000+00:00", True),
    ],
)
async def test_station_alert_skips_restored_events(hass, previous, timestamp, expected) -> None:
    config = _substitute_blueprint(STATION_ALERT, {"price_event_entity": PRICE_EVENT_ENTITY})
    from_state = (
        State(PRICE_EVENT_ENTITY, previous, last_changed=datetime(2026, 11, 30, 12, tzinfo=UTC))
        if previous is not None
        else None
    )
    to_state = State(PRICE_EVENT_ENTITY, timestamp, {"event_type": "price_down"})
    condition = Template(config["conditions"][0]["value_template"], hass)
    trigger = {"from_state": from_state, "to_state": to_state}
    assert condition.async_render({**config["variables"], "trigger": trigger}) is expected


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        (
            {
                "event_type": "price_down",
                "fuel": "Blu Diesel",
                "fuel_name": "Blue Diesel",
                "service_mode": "self",
                "old_price": 1.8,
                "new_price": 1.6,
                "delta": -0.2,
                "unit": "€/L",
            },
            "Station: Blue Diesel (Self) 1.800 → 1.600 €/L (-0.200 €/L).",
        ),
        (
            {
                "event_type": "price_up",
                "fuel": "Metano",
                "service_mode": "served",
                "old_price": 1.6,
                "new_price": 1.8,
                "delta": 0.2,
                "unit": "€/kg",
            },
            "Station: Metano (Served) 1.600 → 1.800 €/kg (0.200 €/kg).",
        ),
    ],
)
async def test_station_alert_renders_notification(hass, language, attributes, expected) -> None:
    config = _substitute_blueprint(
        STATION_ALERT, {"price_event_entity": PRICE_EVENT_ENTITY}, language
    )
    state = State(
        PRICE_EVENT_ENTITY, "2026-11-30T12:00:00+00:00", {"station_name": "Station", **attributes}
    )
    message = Template(config["actions"][0]["variables"]["default_message"], hass)
    assert message.async_render({"trigger": {"to_state": state}}) == _localized_service_mode(
        expected, language
    )


REQUIRED_INPUTS = {
    "cheapest_station_digest.yaml": {},
    "cheapest_station_changed_alert.yaml": {"summary_sensor": "sensor.cheapest"},
    "fuel_price_drop_alert.yaml": {},
    "low_fuel_refuel_assistant.yaml": {"fuel_level": "sensor.fuel_level"},
    "market_summary_price_alert.yaml": {"summary_sensor": "sensor.cheapest", "target_price": 1.65},
    "stale_prices_alert.yaml": {"price_sensors": ["sensor.fuel_price"]},
    STATION_ALERT: {"price_event_entity": PRICE_EVENT_ENTITY},
    "thirty_day_low_alert.yaml": {"price_sensor": "sensor.fuel_price"},
    "weekly_price_recap.yaml": {},
}


@pytest.mark.parametrize("filename", REQUIRED_INPUTS)
async def test_blueprint_validates_with_minimum_inputs(hass, language, filename) -> None:
    config = _substitute_blueprint(filename, REQUIRED_INPUTS[filename], language)
    assert await async_validate_config_item(hass, "automation", config) is not None
    other = _substitute_blueprint(
        filename, REQUIRED_INPUTS[filename], "en" if language == "it" else "it"
    )
    for field in ("variables", "triggers", "conditions", "mode"):
        assert config.get(field) == other.get(field)
    assert config["actions"][-2]["variables"]["message"] == "{{ default_message }}"


@pytest.fixture
def station_device(hass):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "123")},
        serial_number="123",
    )
    registry = er.async_get(hass)
    entity_sources = hass.data.setdefault(DATA_ENTITY_SOURCE, {})
    for name in ("fuel_price", "station_location"):
        entity = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            name,
            suggested_object_id=name,
            config_entry=entry,
            device_id=device.id,
        )
        entity_sources[entity.entity_id] = {"domain": DOMAIN, "config_entry": entry.entry_id}
    hass.states.async_set(
        "sensor.station_location", "Station", {"latitude": 41.9, "longitude": 12.5}
    )
    return device


async def test_price_drop_device_filter_takes_precedence(hass, language, station_device) -> None:
    filename = "fuel_price_drop_alert.yaml"
    inputs = {"station_device": station_device.id, "station_id": "456"}
    config = _substitute_blueprint(filename, inputs, language)
    condition = Template(config["conditions"][0]["value_template"], hass)
    settings = selector(
        load_yaml(str(_blueprint_path(filename, language)))["blueprint"]["input"]["station_device"][
            "selector"
        ]
    )
    assert settings.config["filter"] == [{"integration": DOMAIN}]
    event = {"direction": "down", "new_price": 1.6, "delta": -0.03}
    for station_id, expected in ((123, True), ("456", False)):
        trigger = {"event": {"data": {**event, "station_id": station_id}}}
        assert condition.async_render({**config["variables"], "trigger": trigger}) is expected


@pytest.mark.parametrize("filename", ["fuel_price_drop_alert.yaml", STATION_ALERT])
@pytest.mark.parametrize(
    ("start", "end", "hour", "expected"),
    [
        ("00:00:00", "00:00:00", 2, True),
        ("22:00:00", "07:00:00", 22, False),
        ("22:00:00", "07:00:00", 2, False),
        ("22:00:00", "07:00:00", 7, True),
        ("13:00:00", "15:00:00", 14, False),
    ],
)
async def test_quiet_hours(hass, language, freezer, filename, start, end, hour, expected) -> None:
    freezer.move_to(datetime(2026, 12, 14, hour, tzinfo=dt_util.DEFAULT_TIME_ZONE))
    config = _substitute_blueprint(
        filename,
        {**REQUIRED_INPUTS[filename], "quiet_hours_start": start, "quiet_hours_end": end},
        language,
    )
    validated = await async_validate_config_item(hass, "automation", config)
    quiet_hours = await async_from_config(hass, validated["conditions"][1])
    assert quiet_hours(hass, config["variables"]) is expected


@pytest.mark.parametrize("filename", ["fuel_price_drop_alert.yaml", STATION_ALERT])
@pytest.mark.parametrize(
    ("minutes", "elapsed", "expected"),
    [(10, 9, False), (10, 10, True), (10, None, True), (0, 0, True)],
)
async def test_cooldown(hass, language, freezer, filename, minutes, elapsed, expected) -> None:
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    freezer.move_to(now)
    last = {} if elapsed is None else {"last_triggered": now - timedelta(minutes=elapsed)}
    hass.states.async_set("automation.price_alert", "on", last)
    config = _substitute_blueprint(
        filename, {**REQUIRED_INPUTS[filename], "cooldown_minutes": minutes}, language
    )
    condition = Template(config["conditions"][2]["value_template"], hass)
    assert (
        condition.async_render(
            {**config["variables"], "this": {"entity_id": "automation.price_alert"}}
        )
        is expected
    )


@pytest.fixture
def notifications(hass):
    calls = []

    @callback
    def notify(call):
        calls.append(call.data)

    hass.services.async_register("notify", "test", notify)
    return calls


NOTIFY_ACTION = [
    {
        "action": "notify.test",
        "data": {"title": "{{ title }}", "message": "{{ message }}", "maps_url": "{{ maps_url }}"},
    }
]
MAPS_URL = "https://www.google.com/maps/dir/?api=1&destination=41.9,12.5"


async def _run_actions(hass, filename, language, inputs, variables=None):
    config = _substitute_blueprint(
        filename, {**REQUIRED_INPUTS[filename], "notify_action": NOTIFY_ACTION, **inputs}, language
    )
    validated = await async_validate_config_item(hass, "automation", config)
    script = Script(hass, validated["actions"], filename, "automation")
    await script.async_run({**config.get("variables", {}), **(variables or {})})


async def test_rich_notification_with_custom_message(
    hass, language, station_device, notifications
) -> None:
    trigger = {
        "event": {
            "data": {
                "station_id": 123,
                "station_name": "Station",
                "fuel": "Metano",
                "old_price": 1.8,
                "new_price": 1.6,
                "delta": -0.2,
                "unit": "€/kg",
            }
        }
    }
    await _run_actions(
        hass,
        "fuel_price_drop_alert.yaml",
        language,
        {"message_template": "{{ title }} · {{ default_message }} · {{ maps_url }}"},
        {"trigger": trigger},
    )
    assert len(notifications) == 1
    assert notifications[0]["maps_url"] == MAPS_URL
    assert notifications[0]["message"].startswith(notifications[0]["title"] + " · Station")
    assert "1.600 €/kg" in notifications[0]["message"]
    assert notifications[0]["message"].endswith(MAPS_URL)


@pytest.mark.parametrize(
    ("previous", "new", "only_open", "is_open", "expected"),
    [
        ("1.8", True, False, False, True),
        ("1.8", True, True, True, True),
        ("1.8", True, True, False, False),
        ("1.8", False, False, True, False),
        ("unavailable", True, False, True, False),
    ],
)
async def test_thirty_day_low_trigger_and_condition(
    hass, language, notifications, station_device, previous, new, only_open, is_open, expected
) -> None:
    filename = "thirty_day_low_alert.yaml"
    inputs = {
        "price_sensor": "sensor.fuel_price",
        "only_open": only_open,
        "open_sensor": "binary_sensor.station_open",
    }
    hass.states.async_set("binary_sensor.station_open", "on" if is_open else "off")
    config = _substitute_blueprint(filename, inputs, language)
    assert config["triggers"][0]["attribute"] == "is_30d_low"
    trigger = {
        "entity_id": "sensor.fuel_price",
        "from_state": State("sensor.fuel_price", previous),
        "to_state": State(
            "sensor.fuel_price", "1.6", {"is_30d_low": new, "unit_of_measurement": "€/kg"}
        ),
    }
    context = {"trigger": trigger}
    condition = Template(config["conditions"][0]["value_template"], hass)
    assert bool(condition.async_render({**config["variables"], **context})) is expected
    if expected:
        await _run_actions(hass, filename, language, inputs, context)
        assert notifications[0]["maps_url"] == MAPS_URL
        assert "1.600 €/kg" in notifications[0]["message"]


@pytest.mark.parametrize(
    ("old_id", "new_id", "expected"),
    [("456", "123", True), ("123", "123", False), ("123", None, False), (None, "123", False)],
)
async def test_cheapest_station_change(
    hass, language, notifications, station_device, old_id, new_id, expected
) -> None:
    filename = "cheapest_station_changed_alert.yaml"
    config = _substitute_blueprint(filename, REQUIRED_INPUTS[filename], language)
    assert config["triggers"][0]["attribute"] == "station_id"
    trigger = {
        "from_state": State("sensor.cheapest", "1.7", {"station_id": old_id}),
        "to_state": State(
            "sensor.cheapest",
            "1.6",
            {
                "station_id": new_id,
                "station_name": "Station",
                "unit_of_measurement": "€/L",
            },
        ),
    }
    context = {"trigger": trigger}
    assert (
        bool(Template(config["conditions"][0]["value_template"], hass).async_render(context))
        is expected
    )
    if expected:
        await _run_actions(hass, filename, language, {}, context)
        assert notifications[0]["maps_url"] == MAPS_URL
        assert notifications[0]["message"] == "Station: 1.600 €/L."


@pytest.mark.parametrize("has_match", [True, False])
@pytest.mark.parametrize("use_zone", [True, False])
async def test_low_fuel_compares_only_open_stations(
    hass, language, notifications, station_device, use_zone, has_match
) -> None:
    filename = "low_fuel_refuel_assistant.yaml"
    location = {"latitude": 41.9, "longitude": 12.5}
    hass.states.async_set("zone.home", "0", location)
    inputs = {"location": location, "zone": "zone.home" if use_zone else ""}
    config = _substitute_blueprint(filename, {**REQUIRED_INPUTS[filename], **inputs}, language)
    condition = Template(config["conditions"][0]["value_template"], hass)
    assert condition.async_render(config["variables"])
    assert not condition.async_render({**config["variables"], "zone": "", "location": {}})

    row = {
        "station_id": "123",
        "station_name": "Station",
        "fuel_name": "Gasolio",
        "unit": "€/L",
        "price": 1.6,
        "distance_km": 3.2 if has_match else 20,
    }
    calls = []

    @callback
    def compare(call):
        calls.append(call.data)
        return {"ranking": [{**row, "price": 1.3, "distance_km": 12}, row]}

    hass.services.async_register(
        DOMAIN,
        "compare_stations",
        compare,
        schema=_COMPARE_STATIONS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    await _run_actions(hass, filename, language, inputs)
    assert calls == [
        {
            "only_open": True,
            "exclude_stale": True,
            "fuel_type": "Gasolio",
            "service_mode": "any",
            "sort_by": "price",
            "exclude_suspect": False,
            "round_trip": True,
            "use_vehicle_profile": False,
            **({"zone": "zone.home"} if use_zone else {"location": location}),
        }
    ]
    if has_match:
        assert notifications[0]["maps_url"] == MAPS_URL
        assert "1.600 €/L" in notifications[0]["message"]
        assert "3.2 km" in notifications[0]["message"]
    else:
        assert notifications[0]["maps_url"] == ""
        assert ("Nessun distributore" if language == "it" else "No open station") in notifications[
            0
        ]["message"]


async def test_stale_prices_alert_detects_age_or_stale_flag(
    hass, language, freezer, notifications, station_device
) -> None:
    freezer.move_to(datetime(2026, 12, 14, 12, tzinfo=UTC))
    filename = "stale_prices_alert.yaml"
    hass.states.async_set(
        "sensor.fuel_price",
        "1.6",
        {"friendly_name": "Old price", "last_update": "2026-12-07T12:00:00+00:00"},
    )
    hass.states.async_set(
        "sensor.marked", "1.7", {"friendly_name": "Marked price", "price_is_stale": True}
    )
    hass.states.async_set(
        "sensor.recent",
        "1.8",
        {"friendly_name": "Recent price", "last_update": "2026-12-13T12:00:00+00:00"},
    )
    hass.states.async_set(
        "sensor.missing_date", "1.9", {"friendly_name": "Unknown age", "last_update": "unknown"}
    )
    await _run_actions(
        hass, filename, language, {"price_sensors": ["sensor.recent", "sensor.missing_date"]}
    )
    assert not notifications
    await _run_actions(
        hass,
        filename,
        language,
        {"price_sensors": ["sensor.fuel_price", "sensor.marked", "sensor.recent"]},
    )
    assert notifications[0]["message"].splitlines() == ["- Old price", "- Marked price"]
    assert notifications[0]["maps_url"] == MAPS_URL


@pytest.mark.parametrize("has_rows", [True, False])
async def test_weekly_recap_averages_one_price_per_station(
    hass, language, notifications, station_device, has_rows
) -> None:
    row = {
        "station_id": "123",
        "station_name": "Station",
        "fuel_name": "Metano",
        "unit": "€/kg",
        "price": 1.6,
    }

    @callback
    def compare(call):
        assert call.data["fuel_type"] == "Metano"
        assert call.data["exclude_stale"]
        return {
            "ranking": [
                row,
                {**row, "price": 1.8},
                {**row, "station_id": "456", "price": 2.0},
                {**row, "station_id": "789", "fuel_name": "Metano liquido", "price": 2.5},
            ]
            if has_rows
            else []
        }

    hass.services.async_register(
        DOMAIN,
        "compare_stations",
        compare,
        schema=_COMPARE_STATIONS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    await _run_actions(hass, "weekly_price_recap.yaml", language, {"fuel_type": "Metano"})
    if has_rows:
        assert notifications[0]["maps_url"] == MAPS_URL
        for fragment in ("1.600 €/kg", "1.800 €/kg", "0.200 €/kg"):
            assert fragment in notifications[0]["message"]
    else:
        assert notifications[0]["maps_url"] == ""
        assert ("Nessun prezzo" if language == "it" else "No valid prices") in notifications[0][
            "message"
        ]
