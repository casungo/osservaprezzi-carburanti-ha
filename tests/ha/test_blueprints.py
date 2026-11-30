from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import voluptuous as vol
import yaml

from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.core import State
from homeassistant.helpers.selector import selector
from homeassistant.helpers.service import async_prepare_call_from_config
from homeassistant.helpers.template import Template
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
    assert radius.config == {
        "min": 0.1,
        "max": 200,
        "step": 0.1,
        "unit_of_measurement": "km",
        "mode": "box",
    }


@pytest.mark.parametrize(("radius", "expected"), [("0.1", 0.1), ("200", 200.0)])
def test_search_registry_schema_accepts_radius(radius: str, expected: float) -> None:
    validated = _SEARCH_REGISTRY_SCHEMA({"radius_km": radius})
    assert validated["radius_km"] == expected


@pytest.mark.parametrize("radius", [0, -0.1, 200.1])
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
        assert metadata["homeassistant"]["min_version"] == "2026.3.0"
        for field in ("triggers", "conditions", "actions"):
            assert isinstance(blueprint[field], list), (path, field)
            assert field.removesuffix("s") not in blueprint, (path, field)
        assert all(
            "trigger" in trigger and "platform" not in trigger for trigger in blueprint["triggers"]
        )
        inputs = metadata.get("input")
        assert isinstance(inputs, dict), path

        for item in _walk(blueprint):
            if isinstance(item, InputReference):
                assert item.name in inputs, (path, item.name)
            if not isinstance(item, dict):
                continue
            selector = item.get("selector", {})
            if "entity" in selector:
                assert "filter" in selector["entity"], (path, selector)
                assert "domain" not in selector["entity"], (path, selector)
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
async def test_notification_messages_render_price_units(hass, unit, expected) -> None:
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
        path = BLUEPRINT_DIR / filename
        blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
        message = next(
            action["variables"]["message"]
            for action in blueprint["actions"]
            if "message" in action.get("variables", {})
        )
        rendered = Template(message, hass).async_render(variables)
        for fragment in expected_fragments:
            assert fragment in rendered


def _substitute_blueprint(filename: str, inputs: dict[str, Any]) -> dict[str, Any]:
    blueprint = Blueprint(
        load_yaml(str(BLUEPRINT_DIR / filename)), schema=AUTOMATION_BLUEPRINT_SCHEMA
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
    hass, origin_inputs, expected_origin
) -> None:
    actions = _substitute_blueprint(
        "cheapest_station_digest.yaml",
        {
            "quantity": 12.5,
            "sort_by": "distance",
            "exclude_stale": True,
            **origin_inputs,
        },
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
        "quantity": 12.5,
        "sort_by": "distance",
        **expected_origin,
    }

    message = Template(actions[2]["variables"]["message"], hass)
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
    distance = " · 2.5 km" if expected_origin else ""
    assert rendered == (
        f"1. First station (Served): 1.600 €/L{distance} (estimated total €20.00, savings €4.00)\n"
        "2. Second station (Served): 1.600 €/L (estimated total €20.00, savings €4.00)"
    )


@pytest.mark.parametrize(
    ("target_price", "new_price", "delta", "expected"),
    [
        (1.7, 1.6, -0.01, True),
        (1.7, 1.7, -0.5, False),
        (1.7, 1.8, -0.5, False),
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
    hass, fuel, fuel_name, expected_match
) -> None:
    path = BLUEPRINT_DIR / "fuel_price_drop_alert.yaml"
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
    message = Template(blueprint["actions"][0]["variables"]["message"], hass)
    assert condition.async_render(variables) is expected_match
    display_fuel = event.get("fuel_name", event["fuel"])
    assert f"Station: {display_fuel} (Self)" in message.async_render(variables)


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
        ("1.6", {"service_mode": "served"}, "market summary: 1.600 (Served)."),
        ("1.6", {"unit_of_measurement": "€/L"}, "market summary: 1.600 €/L."),
        ("1.6", {"brand": "Brand", "station_name": None}, "market summary: 1.600 (Brand)."),
        ("1.6", {}, "market summary: 1.600."),
        ("unavailable", {}, "market summary: unavailable."),
    ],
)
async def test_market_summary_price_alert(hass, price_state, attributes, expected) -> None:
    path = BLUEPRINT_DIR / "market_summary_price_alert.yaml"
    blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)  # noqa: S506
    assert blueprint["triggers"] == [
        {
            "trigger": "numeric_state",
            "entity_id": InputReference("summary_sensor"),
            "below": InputReference("target_price"),
        }
    ]
    assert blueprint["actions"][1]["default"] == InputReference("notify_action")
    message = Template(blueprint["actions"][0]["variables"]["message"], hass)
    state = State("sensor.market_summary", price_state, attributes)
    assert message.async_render({"trigger": {"to_state": state}}) == expected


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
    }
    assert config["actions"][1]["default"] == notify_action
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
        ({}, {"event_type": ""}, False),
        ({"fuel": " blu DIESEL "}, {}, True),
        ({"fuel": " blue DIESEL "}, {}, True),
        ({"fuel": "Gasolio"}, {}, False),
        ({"service_mode": "self"}, {}, True),
        ({"service_mode": "served"}, {}, False),
        ({"target_price": 1.7}, {}, True),
        ({"target_price": 1.6}, {}, False),
        ({"target_price": 1.5}, {}, False),
        ({"event_types": ["price_up"], "target_price": 1.5}, {"event_type": "price_up"}, True),
        ({"event_types": ["price_up"], "target_price": 1.6}, {"event_type": "price_up"}, False),
        ({"event_types": ["price_up"], "target_price": 1.7}, {"event_type": "price_up"}, False),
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
async def test_station_alert_renders_notification(hass, attributes, expected) -> None:
    config = _substitute_blueprint(STATION_ALERT, {"price_event_entity": PRICE_EVENT_ENTITY})
    state = State(
        PRICE_EVENT_ENTITY, "2026-11-30T12:00:00+00:00", {"station_name": "Station", **attributes}
    )
    message = Template(config["actions"][0]["variables"]["message"], hass)
    assert message.async_render({"trigger": {"to_state": state}}) == expected
