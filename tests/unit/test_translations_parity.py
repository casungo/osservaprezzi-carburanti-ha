from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from string import Formatter

from custom_components.osservaprezzi_carburanti import const
from custom_components.osservaprezzi_carburanti.binary_sensor import (
    SERVICE_BINARY_SENSOR_DESCRIPTIONS,
)

ROOT = Path(__file__).resolve().parents[2] / "custom_components" / "osservaprezzi_carburanti"
SOURCE = ROOT / "strings.json"
TRANSLATIONS = ROOT / "translations"
FILES = (SOURCE, *sorted(TRANSLATIONS.glob("*.json")))


def leaves(value: object, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], object]:
    if isinstance(value, dict):
        return {
            key: leaf
            for name, child in value.items()
            for key, leaf in leaves(child, (*path, name)).items()
        }
    return {path: value}


def translations() -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in FILES]


def test_translation_leaves_and_placeholders() -> None:
    assert {"de.json", "en.json", "fr.json", "it.json"} <= {path.name for path in FILES[1:]}
    assert SOURCE.read_bytes() == (TRANSLATIONS / "en.json").read_bytes()
    documents = [leaves(document) for document in translations()]
    expected = documents[0]
    for path, document in zip(FILES, documents, strict=True):
        assert document.keys() == expected.keys(), f"Translation keys differ in {path}"
        for key, value in document.items():
            assert isinstance(value, str), f"Invalid translation {path}: {key}"
            assert value.strip(), f"Empty translation {path}: {key}"
            placeholders = {name for _, name, _, _ in Formatter().parse(value) if name is not None}
            original = {
                name for _, name, _, _ in Formatter().parse(expected[key]) if name is not None
            }
            assert placeholders == original, f"Placeholder mismatch in {path}: {key}"


def test_station_repair_placeholders() -> None:
    for document in translations():
        issue = document["issues"]["station_not_found"]
        steps = issue["fix_flow"]["step"]
        assert steps["zone"]["description"].strip()
        for step in steps.values():
            assert step.get("data", {}).keys() == step.get("data_description", {}).keys()
        for message in (
            issue["title"],
            steps["remove_station"]["description"],
        ):
            assert {name for _, name, _, _ in Formatter().parse(message) if name is not None} == {
                "station",
                "station_id",
            }

        assert {
            name
            for _, name, _, _ in Formatter().parse(steps["init"]["description"])
            if name is not None
        } == {"station", "station_id", "previous_location"}


def test_next_schedule_change_translates_attribute_values() -> None:
    for document in translations():
        sensors = document["entity"]["sensor"]
        assert "station_name" not in sensors
        assert "state" not in sensors["next_change"]
        change_type = sensors["next_change"]["state_attributes"]["change_type"]
        assert set(change_type["state"]) == {
            "opens_at",
            "closes_at",
            "always_open",
            "no_schedule",
            "no_opening",
        }


def parse_service_names(text: str) -> dict[str, set[str]]:
    """Read service and field names from the repository's indentation-based YAML."""
    services: dict[str, set[str]] = {}
    service = None
    in_fields = False
    for line in text.splitlines():
        if match := re.fullmatch(r"([a-z_][a-z_0-9]*):\s*(?:#.*)?", line):
            service = match.group(1)
            services[service] = set()
            in_fields = False
        elif re.fullmatch(r"  fields:\s*(?:#.*)?", line):
            assert service is not None
            in_fields = True
        elif re.match(r"  \S", line):
            in_fields = False
        elif in_fields and (match := re.fullmatch(r"    ([a-z_][a-z_0-9]*):\s*(?:#.*)?", line)):
            assert service is not None
            services[service].add(match.group(1))
    assert services, "No services found in services.yaml"
    return services


def test_service_field_parity() -> None:
    text = (ROOT / "services.yaml").read_text(encoding="utf-8")
    services = parse_service_names(text)
    translated = translations()[0]["services"]
    assert services.keys() == translated.keys()
    for name, fields in services.items():
        assert fields == set(translated[name].get("fields", {})), name

    assert re.search(
        r"^compare_stations:[ \t]*\n(?: +[^\n]*\n)*?"
        r"^    service_mode:[ \t]*\n(?: {6}[^\n]*\n)*?"
        r"^      selector:[ \t]*\n        select:[ \t]*\n"
        r"(?: {10}[^\n]*\n)*?^          translation_key: service_mode[ \t]*$",
        text,
        re.MULTILINE,
    )


def test_icon_translation_keys() -> None:
    strings = translations()[0]
    icons = json.loads((ROOT / "icons.json").read_text(encoding="utf-8"))
    assert icons["services"].keys() == strings["services"].keys()
    assert icons["entity"].keys() == strings["entity"].keys()
    for platform, entities in strings["entity"].items():
        icon_keys = icons["entity"][platform].keys()
        orphaned = icon_keys - entities.keys()
        assert not orphaned, f"Orphaned {platform} icons: {sorted(orphaned)}"
        missing = entities.keys() - icon_keys
        assert not missing, f"Missing {platform} icons: {sorted(missing)}"

        for key, icon in icons["entity"][platform].items():
            state_attributes = strings["entity"][platform][key].get("state_attributes", {})
            for attribute, attribute_icon in icon.get("state_attributes", {}).items():
                assert attribute in state_attributes
                assert (
                    attribute_icon.get("state", {}).keys()
                    <= state_attributes[attribute]["state"].keys()
                )


def test_static_translation_keys() -> None:
    document = translations()[0]
    service_yaml = (ROOT / "services.yaml").read_text(encoding="utf-8")
    service_selector_keys = set(
        re.findall(
            r"^      selector:[ \t]*\n        select:[ \t]*\n"
            r"(?: {10,}[^\n]*\n)*?          translation_key: ([\w-]+)[ \t]*$",
            service_yaml,
            re.MULTILINE,
        )
    )
    referenced_keys: dict[str, set[str]] = {
        "exceptions": set(),
        "issues": set(),
        "selector": service_selector_keys,
    }
    assert service_selector_keys <= document["selector"].keys()
    for path in ROOT.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        constants = {
            node.targets[0].id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg != "translation_key":
                        continue
                    value = keyword.value
                    key = (
                        value.value
                        if isinstance(value, ast.Constant)
                        else constants.get(value.id, vars(const).get(value.id))
                        if isinstance(value, ast.Name)
                        else None
                    )
                    if not isinstance(key, str):
                        continue
                    function = (
                        node.func.attr
                        if isinstance(node.func, ast.Attribute)
                        else node.func.id
                        if isinstance(node.func, ast.Name)
                        else ""
                    )
                    if function in {"async_create_issue", "create_issue"}:
                        section = document["issues"]
                        referenced_keys["issues"].add(key)
                    elif function.endswith("SelectorConfig"):
                        section = document["selector"]
                        referenced_keys["selector"].add(key)
                    elif function == "DeviceInfo":
                        section = document["device"]
                    elif function.endswith("EntityDescription"):
                        section = document["entity"][path.stem]
                    else:
                        section = document["exceptions"]
                        referenced_keys["exceptions"].add(key)
                    assert key in section, f"{path.name}:{node.lineno}: {key}"
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                value = node.value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    for target in targets:
                        if (
                            isinstance(target, ast.Attribute)
                            and target.attr == "_attr_translation_key"
                        ) or (
                            isinstance(target, ast.Name) and target.id == "_attr_translation_key"
                        ):
                            assert value.value in document["entity"][path.stem], (
                                f"{path.name}:{node.lineno}: {value.value}"
                            )

    for section_name, keys in referenced_keys.items():
        orphaned = document[section_name].keys() - keys
        assert not orphaned, f"Orphaned translations in {section_name}: {sorted(orphaned)}"


def test_service_entity_translation_keys() -> None:
    strings = translations()[0]["entity"]["binary_sensor"]
    icons = json.loads((ROOT / "icons.json").read_text(encoding="utf-8"))["entity"]["binary_sensor"]
    for description in SERVICE_BINARY_SENSOR_DESCRIPTIONS:
        assert description.translation_key in strings
        assert description.translation_key in icons
