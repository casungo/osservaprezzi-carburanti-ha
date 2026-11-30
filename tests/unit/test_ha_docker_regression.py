"""Tests for bounded Home Assistant Docker regression logs."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture(scope="module")
def regression_script() -> ModuleType:
    """Load the regression script without invoking Docker or its CLI."""
    script_path = Path(__file__).parents[2] / "scripts" / "ha_docker_regression.py"
    spec = importlib.util.spec_from_file_location("ha_docker_regression", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_restore_config_ownership_uses_selected_image(
    regression_script: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: 123, raising=False)
    monkeypatch.setattr(os, "getgid", lambda: 456, raising=False)
    run = Mock()
    monkeypatch.setattr(regression_script, "_run", run)
    image = "ghcr.io/home-assistant/home-assistant:test"
    docker_env = {"DOCKER_API_VERSION": "1.44"}

    regression_script._restore_config_ownership(str(tmp_path), image, docker_env)

    run.assert_called_once_with(
        [
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "chown",
            "-v",
            f"{tmp_path}:/config",
            image,
            "-R",
            "123:456",
            "/config",
        ],
        timeout=120,
        env=docker_env,
    )


@pytest.mark.parametrize(
    ("logs", "limit", "expected"),
    [
        ("", 3, ""),
        ("one\ntwo", 3, "one\ntwo"),
        ("one\ntwo\nthree", 3, "one\ntwo\nthree"),
        ("one\ntwo\nthree\nfour", 3, "two\nthree\nfour"),
    ],
)
def test_log_tail_is_bounded_and_ordered(
    regression_script: ModuleType, logs: str, limit: int, expected: str
) -> None:
    assert regression_script._log_tail(logs, limit) == expected


def test_log_failure_context_preserves_stage_and_return_code(
    regression_script: ModuleType,
) -> None:
    logs = "\n".join(f"line-{index}" for index in range(100))

    result = regression_script._log_failure_context(
        "container startup", logs, "test-container", return_code=17
    )

    assert "Failure stage: container startup" in result
    assert "Return code: 17" in result
    assert "line-19" not in result
    assert "line-20\nline-21" in result
    assert result.index("line-20") < result.index("line-99")
    assert "docker logs test-container" in result


@pytest.mark.parametrize("allow_expected_upstream_errors", [False, True])
def test_log_check_rejects_integration_frame_warning(
    regression_script: ModuleType, allow_expected_upstream_errors: bool
) -> None:
    check_logs = regression_script._assert_no_error_logs
    check_logs("Detected that custom integration 'other_integration' uses a deprecated API", "ha")
    with pytest.raises(AssertionError, match="integration log check"):
        check_logs(
            f"WARNING [homeassistant.helpers.frame] Detected that custom integration "
            f"'{regression_script.DOMAIN}' uses a deprecated API",
            "ha",
            allow_expected_upstream_errors=allow_expected_upstream_errors,
        )


def test_copy_integration_excludes_bytecode(
    regression_script: ModuleType,
    tmp_path: Path,
) -> None:
    repo_root = tmp_path / "repo"
    source = repo_root / "custom_components" / regression_script.DOMAIN
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("", encoding="utf-8")
    bytecode = source / "__pycache__"
    bytecode.mkdir()
    (bytecode / "module.pyc").write_bytes(b"cached")

    config_dir = tmp_path / "config"
    regression_script._copy_integration(repo_root, config_dir)

    copied = config_dir / "custom_components" / regression_script.DOMAIN
    assert (copied / "__init__.py").is_file()
    assert not (copied / "__pycache__").exists()


def test_docker_config_declares_profile_and_station_ids(
    regression_script: ModuleType,
    tmp_path: Path,
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()

    regression_script._write_ha_config(config_dir, "lived", ["54233", "54234"])

    configuration = (config_dir / "configuration.yaml").read_text(encoding="utf-8")
    assert "ha_docker_probe:" in configuration
    assert "profile: lived" in configuration
    assert "    - '54233'" in configuration
    assert "    - '54234'" in configuration


@pytest.fixture(params=["2.0", "3.0"])
def station_cache(request: pytest.FixtureRequest) -> dict:
    station = {"id": "54233", "latitude": 41.9028, "longitude": 12.4964}
    if request.param == "2.0":
        return {"version": request.param, "stations": {"54233": station}}
    return {
        "version": request.param,
        "fields": list(station),
        "stations": [list(station.values())],
    }


def test_discovery_contract_accepts_both_cache_formats(
    regression_script: ModuleType,
    station_cache: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    tmp_path: Path,
) -> None:
    storage = tmp_path / ".storage"
    storage.mkdir()
    (storage / f"{regression_script.DOMAIN}_cache.json").write_text(
        json.dumps(station_cache), encoding="utf-8"
    )

    def run(command, *, timeout, env):
        assert command[:5] == ["docker", "exec", "test-container", "python", "-c"]
        assert timeout == 60
        assert env == {}
        exec(command[5].replace('"/config/.storage/', f'"{storage}/'), {})  # noqa: S102
        return SimpleNamespace(stdout=capsys.readouterr().out)

    monkeypatch.setattr(regression_script, "_run", run)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    assert regression_script._run_discovery_contract("test-container", {}) == {
        "count": 1,
        "nearest_station_id": "54233",
    }


def test_lived_profile_requires_persisted_home_assistant_data(
    regression_script: ModuleType,
    tmp_path: Path,
    station_cache: dict,
) -> None:
    storage = tmp_path / ".storage"
    storage.mkdir()
    (storage / "core.config_entries").write_text(
        '{"data": {"entries": [{"domain": "osservaprezzi_carburanti"}]}}',
        encoding="utf-8",
    )
    (storage / "core.entity_registry").write_text(
        '{"data": {"entities": [{"platform": "osservaprezzi_carburanti"}]}}',
        encoding="utf-8",
    )
    (storage / "osservaprezzi_carburanti_cache.json").write_text(
        json.dumps(station_cache),
        encoding="utf-8",
    )

    assert regression_script._assert_persisted_profile(tmp_path) == {
        "config_entries": 1,
        "entity_registry_entries": 1,
        "cached_stations": 1,
    }


def test_lived_profile_requires_multi_day_recorder_history(
    regression_script: ModuleType,
    tmp_path: Path,
) -> None:
    (tmp_path / "lived-profile-builder.json").write_text('{"boot_count": 4}', encoding="utf-8")
    database_path = tmp_path / "home-assistant_v2.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE states (last_updated_ts REAL)")
        connection.executemany(
            "INSERT INTO states VALUES (?)",
            [(time.time() - offset * 86400,) for offset in range(14)],
        )

    summary = regression_script._assert_aged_profile(tmp_path)

    assert summary["boots"] == 4
    assert summary["history_days"] == 14
    assert summary["history_span_days"] == 13.0
