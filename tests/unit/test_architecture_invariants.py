"""Enforce repository and Home Assistant integration invariants in code."""

from __future__ import annotations

import ast
import json
import re
import struct
from functools import cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

from custom_components.osservaprezzi_carburanti import const

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENT_ROOT = REPO_ROOT / "custom_components" / "osservaprezzi_carburanti"
CORE_MANAGED_REQUIREMENTS = frozenset({"aiohttp", "cronsim", "homeassistant", "voluptuous"})
ENTITY_BASES = frozenset({"BinarySensorEntity", "ButtonEntity", "EventEntity", "SensorEntity"})
BLOCKING_OS_ATTRS = frozenset(
    {"listdir", "makedirs", "remove", "replace", "scandir", "stat", "unlink", "walk"}
)
BLOCKING_PATH_ATTRS = frozenset(
    {"mkdir", "open", "read_bytes", "read_text", "stat", "unlink", "write_bytes", "write_text"}
)
BLOCKING_SSL_ATTRS = frozenset(
    {
        "load_cert_chain",
        "load_default_certs",
        "load_verify_locations",
        "set_default_verify_paths",
    }
)
FORBIDDEN_PROPERTY_ATTRS = (
    frozenset({"async_add_executor_job", "async_get_clientsession", "get_async_client"})
    | BLOCKING_PATH_ATTRS
)


def _component_trees() -> list[tuple[Path, ast.Module]]:
    return [
        (path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        for path in sorted(COMPONENT_ROOT.glob("*.py"))
    ]


def _walk_without_nested_sync_defs(node: ast.AST) -> list[ast.AST]:
    """Yield AST descendants inside an async function, skipping nested sync helpers."""
    nodes: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(node))
    while stack:
        current = stack.pop()
        if isinstance(current, ast.FunctionDef):
            continue
        nodes.append(current)
        stack.extend(ast.iter_child_nodes(current))
    return nodes


def _call_name(call: ast.Call) -> tuple[str | None, str | None]:
    if isinstance(call.func, ast.Name):
        return None, call.func.id
    if isinstance(call.func, ast.Attribute):
        owner = call.func.value.id if isinstance(call.func.value, ast.Name) else None
        return owner, call.func.attr
    return None, None


def test_manifest_invariants() -> None:
    """Enforce stable integration metadata and forbid pinning HA Core dependencies."""
    manifest = json.loads((COMPONENT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["domain"] == "osservaprezzi_carburanti"
    assert manifest["integration_type"] == "hub"
    assert manifest["single_config_entry"] is True
    assert manifest["iot_class"] == "cloud_polling"
    assert manifest["config_flow"] is True

    for requirement in manifest.get("requirements", []):
        package = re.split(r"[<>=!~;\[\s]", str(requirement), maxsplit=1)[0].strip().lower()
        assert package not in CORE_MANAGED_REQUIREMENTS, (
            f"Do not declare Home Assistant Core dependency {package!r} in manifest.json "
            "(for example, cronsim is provided by HA Core)."
        )


def test_bundled_brand_images() -> None:
    """Check brand PNG metadata and size without an image decoder."""
    for filename in (
        "icon.png",
        "icon@2x.png",
        "logo.png",
        "logo@2x.png",
        "dark_logo.png",
        "dark_logo@2x.png",
    ):
        path = COMPONENT_ROOT / "brand" / filename
        assert path.is_file(), f"Missing brand image {filename}"
        png = path.read_bytes()
        assert len(png) <= 250_000, f"{filename} exceeds 250 KB"
        assert png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"), filename
        assert len(png) >= 33, f"Incomplete IHDR in {filename}"
        width, height = struct.unpack_from(">II", png, 16)
        side = 512 if "@2x" in filename else 256
        assert height == side, filename
        if filename.startswith("icon"):
            assert width == side, filename
        else:
            assert side <= width <= 5 * side, filename


def test_hacs_blueprint_and_manifest_metadata() -> None:
    """Check shared identity, HA compatibility, and the integration release version."""
    hacs = json.loads((REPO_ROOT / "hacs.json").read_text(encoding="utf-8"))
    manifest = json.loads((COMPONENT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert hacs["name"] == manifest["name"]
    assert manifest["domain"] == const.DOMAIN == COMPONENT_ROOT.name
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[{re.escape(manifest['version'])}\](?:\s|$)", changelog, re.M)

    blueprint_root = REPO_ROOT / "blueprints"
    blueprints = sorted(blueprint_root.rglob("*.yaml")) + sorted(blueprint_root.rglob("*.yml"))
    assert blueprints, "No blueprints found"
    for path in blueprints:
        # Metadata only. BaseLoader leaves HA's tagged !input references as plain scalars.
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)  # noqa: S506
        metadata = document["blueprint"]
        assert metadata["homeassistant"]["min_version"] == hacs["homeassistant"], path
        rel_parts = path.relative_to(blueprint_root).parts
        assert rel_parts[:2] == (
            metadata["domain"],
            manifest["domain"],
        ), path
        assert rel_parts[2:-1] in {(), ("en",)}, path


def test_quality_scale_rules() -> None:
    """Validate rule states and verify the artifacts of completed rules."""
    quality_scale = yaml.safe_load(
        (COMPONENT_ROOT / "quality_scale.yaml").read_text(encoding="utf-8")
    )
    assert isinstance(quality_scale, dict)
    assert quality_scale.keys() == {"rules"}
    rules = quality_scale["rules"]
    assert isinstance(rules, dict)
    assert rules
    statuses = {}
    for rule, entry in rules.items():
        assert isinstance(rule, str)
        assert rule.strip()
        assert isinstance(entry, (str, dict)), rule
        if isinstance(entry, dict):
            assert "status" in entry, rule
            assert entry.keys() <= {"status", "comment"}, rule
            status = entry["status"]
        else:
            status = entry
        assert status in ("done", "exempt", "todo"), rule
        if status == "exempt":
            assert isinstance(entry, dict), rule
            comment = entry.get("comment")
            assert isinstance(comment, str), rule
            assert comment.strip(), rule
        statuses[rule] = status

    for rule, artifact in {
        "diagnostics": "diagnostics.py",
        "repair-issues": "repairs.py",
        "icon-translations": "icons.json",
        "brands": "brand/icon.png",
    }.items():
        assert (statuses[rule] == "done") == (COMPONENT_ROOT / artifact).is_file(), rule


def test_no_raw_aiohttp_client_session_in_component() -> None:
    """All HTTP calls must reuse Home Assistant's managed client session."""
    for path, tree in _component_trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                _, attr = _call_name(node)
                assert attr != "ClientSession", (
                    f"Do not instantiate ClientSession directly in {path.name}:{node.lineno}; "
                    "use async_get_clientsession(hass)."
                )


def test_no_blocking_io_in_async_component_functions() -> None:
    """Forbid blocking file, sleep, network, and SSL calls directly inside async functions."""
    violations: list[str] = []
    for path, tree in _component_trees():
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            for child in _walk_without_nested_sync_defs(node):
                if not isinstance(child, ast.Call):
                    continue
                owner, attr = _call_name(child)
                if owner is None and attr == "open":
                    violations.append(f"{path.name}:{child.lineno} open() in {node.name}")
                elif owner == "time" and attr == "sleep":
                    violations.append(f"{path.name}:{child.lineno} time.sleep() in {node.name}")
                elif owner in {"urllib", "requests"}:
                    violations.append(f"{path.name}:{child.lineno} {owner}.{attr}() in {node.name}")
                elif owner == "os" and attr in BLOCKING_OS_ATTRS:
                    violations.append(f"{path.name}:{child.lineno} os.{attr}() in {node.name}")
                elif owner == "glob" and attr in {"glob", "iglob"}:
                    violations.append(f"{path.name}:{child.lineno} glob.{attr}() in {node.name}")
                elif (
                    attr in BLOCKING_PATH_ATTRS and owner not in {"asyncio", "dt_util"}
                ) or attr in BLOCKING_SSL_ATTRS:
                    violations.append(f"{path.name}:{child.lineno} .{attr}() in {node.name}")
    assert not violations, "Blocking call(s) found inside async functions:\n" + "\n".join(
        violations
    )


def test_entities_disable_polling() -> None:
    """Every sensor and event entity must use push updates."""
    coordinated_bases = {"OsservaprezziBaseEntity", "ScheduleAwareEntity", "CoordinatorEntity"}
    for path, tree in _component_trees():
        entity_bases = set(ENTITY_BASES) - {"ButtonEntity"} | coordinated_bases
        push_bases = coordinated_bases.copy()
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [base.value if isinstance(base, ast.Subscript) else base for base in node.bases]
            base_names = {
                base.id if isinstance(base, ast.Name) else base.attr
                for base in bases
                if isinstance(base, (ast.Name, ast.Attribute))
            }
            polling_setting = next(
                (
                    stmt.value
                    for stmt in reversed(node.body)
                    if isinstance(stmt, (ast.Assign, ast.AnnAssign))
                    and stmt.value is not None
                    and any(
                        isinstance(target, ast.Name) and target.id == "_attr_should_poll"
                        for target in (
                            stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                        )
                    )
                ),
                None,
            )
            disables_polling = (
                bool(base_names & push_bases)
                if polling_setting is None
                else isinstance(polling_setting, ast.Constant) and polling_setting.value is False
            )
            if base_names & entity_bases:
                entity_bases.add(node.name)
                assert disables_polling, (
                    f"Entity class {node.name} in {path.name}:{node.lineno} must inherit "
                    "push updates or set `_attr_should_poll = False`."
                )
            if disables_polling:
                push_bases.add(node.name)


def test_entity_properties_do_no_io_or_executor_calls() -> None:
    """Entity properties must stay synchronous, cheap, and free of I/O."""
    for filename in ("entity.py", "sensor.py", "binary_sensor.py", "button.py", "event.py"):
        path = COMPONENT_ROOT / filename
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for item in cls.body:
                if not isinstance(item, ast.FunctionDef):
                    continue
                is_property = any(
                    isinstance(dec, ast.Name) and dec.id == "property"
                    for dec in item.decorator_list
                )
                if not is_property:
                    continue
                for child in ast.walk(item):
                    if not isinstance(child, ast.Call):
                        continue
                    owner, attr = _call_name(child)
                    assert not (owner is None and attr == "open"), (
                        f"Blocking open() in property {cls.name}.{item.name} ({path.name}:{child.lineno})"
                    )
                    assert attr not in FORBIDDEN_PROPERTY_ATTRS, (
                        f"I/O call .{attr}() in property {cls.name}.{item.name} "
                        f"({path.name}:{child.lineno})"
                    )


def test_global_services_only_registered_in_services_module() -> None:
    """Service registration/removal belongs in services.py, never in platform modules."""
    for path, tree in _component_trees():
        if path.name == "services.py":
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                _, attr = _call_name(node)
                assert attr != "async_register_admin_service", (
                    f"Register admin services only in services.py, not {path.name}:{node.lineno}"
                )
                assert attr not in {"async_register", "async_remove"} or (
                    isinstance(node.func, ast.Attribute)
                    and not (
                        isinstance(node.func.value, ast.Attribute)
                        and node.func.value.attr == "services"
                    )
                ), f"Register/remove services only in services.py, not {path.name}:{node.lineno}"


def test_no_unpublished_zone_search_endpoint() -> None:
    """Forbid POST /ospzApi/search/zone; discovery must use the local MIMIT CSV registry."""
    for path in sorted(COMPONENT_ROOT.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert "search/zone" not in source.lower(), (
            f"Do not call the unpublished /ospzApi/search/zone endpoint in {path.name}; "
            "run station discovery locally over the MIMIT registry CSV (IODL 2.0)."
        )


def test_api_rate_limit_interval_respected() -> None:
    """Keep outbound station API requests spaced by at least 2 seconds."""
    assert const.API_REQUEST_INTERVAL_SECONDS >= 2


def test_unit_requirements_exclude_home_assistant_and_voluptuous() -> None:
    """Keep Home Assistant and its schema library out of the unit-test environment."""
    forbidden = frozenset({"homeassistant", "voluptuous"})
    lines = (REPO_ROOT / "requirements-test.txt").read_text(encoding="utf-8").splitlines()
    for raw in lines:
        line = raw.split("#", maxsplit=1)[0].strip()
        if not line:
            continue
        package = re.split(r"[<>=!~;\[\s]", line, maxsplit=1)[0].strip().lower()
        assert package not in forbidden, (
            f"Do not add {package!r} to requirements-test.txt. "
            "Test Home Assistant and Voluptuous contracts in tests/ha/."
        )


@cache
def _markdown_content(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return re.sub(r"^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?^ {0,3}\1[ 	]*$", "", text, flags=re.M | re.S)


@cache
def _markdown_anchors(path: Path) -> set[str]:
    text = _markdown_content(path)
    anchors = set(re.findall(r"""<a\b[^>]*\b(?:name|id)=["']([^"']+)["']""", text))
    headings = re.finditer(r"^ {0,3}#{1,6}[ \t]+(.+?)\s*#*\s*$|^([^\n]+)\n[=-]+[ \t]*$", text, re.M)
    generated: set[str] = set()
    for match in headings:
        heading = match.group(1) or match.group(2)
        heading = re.sub(r"\[([^\]]+)\]\([^)]*\)|<[^>]+>", r"\1", heading)
        slug = re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
        anchor = slug
        suffix = 1
        while anchor in generated:
            anchor = f"{slug}-{suffix}"
            suffix += 1
        generated.add(anchor)
    return anchors | generated


def test_markdown_local_links_resolve() -> None:
    """Ensure local Markdown links and images resolve, including heading fragments."""
    markdown_files = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "README.en.md",
        REPO_ROOT / "CHANGELOG.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "SECURITY.md",
        *sorted((REPO_ROOT / "docs").rglob("*.md")),
    ]
    # Match the destination after the label so a linked image exposes both targets.
    link_pattern = re.compile(r"\]\([ \t]*(?:<([^>\n]*)>|((?:[^()\s]|\([^()\n]*\))+))(?=\s|\))")
    broken: list[str] = []
    for doc_path in markdown_files:
        for match in link_pattern.finditer(_markdown_content(doc_path)):
            raw_target = match.group(1) or match.group(2) or ""
            target = urlsplit(raw_target)
            if target.scheme or target.netloc:
                continue
            resolved = (
                (doc_path.parent / unquote(target.path)).resolve() if target.path else doc_path
            )
            fragment = unquote(target.fragment)
            if not resolved.exists() or (
                fragment
                and resolved.suffix.lower() == ".md"
                and fragment not in _markdown_anchors(resolved)
            ):
                broken.append(f"{doc_path.relative_to(REPO_ROOT)} -> {raw_target}")
    assert not broken, "Broken local Markdown link(s):\n" + "\n".join(broken)
