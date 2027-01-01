"""Tests for bounded Home Assistant Docker regression logs."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call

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


@pytest.mark.parametrize(
    ("flags", "tags"),
    [
        ([], ("v2.8.0", "v3.0.0")),
        (["--upgrade-from", "v3.0.0", "--upgrade-from", "v2.8.0"], ("v3.0.0", "v2.8.0")),
    ],
)
def test_upgrade_sources_get_separate_profiles(
    regression_script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    flags: list[str],
    tags: tuple[str, ...],
) -> None:
    def build_profile(repo_root, output, *args, integration_root=None):
        profile = output / "lived-config"
        profile.mkdir()
        return profile, {}, {}

    sources = (tmp_path / "source-1", tmp_path / "source-2")
    extract = Mock(side_effect=sources)
    build = Mock(side_effect=build_profile)
    run_profile = Mock()
    monkeypatch.setattr(sys, "argv", ["ha_docker_regression.py", "--workers", "1", *flags])
    monkeypatch.setattr(regression_script.tempfile, "mkdtemp", lambda **kwargs: str(tmp_path))
    monkeypatch.setattr(regression_script, "_run", Mock(return_value=SimpleNamespace(returncode=0)))
    monkeypatch.setattr(regression_script, "_extract_tagged_integration", extract)
    monkeypatch.setattr(regression_script, "_build_lived_profile", build)
    monkeypatch.setattr(regression_script, "_run_profile", run_profile)
    for function in (
        "_replace_integration",
        "_copy_probe",
        "_copy_integration",
        "_restore_config_ownership",
        "_assert_persisted_profile",
        "_assert_aged_profile",
        "_checkpoint_recorder_database",
        "_write_ha_config",
    ):
        monkeypatch.setattr(regression_script, function, Mock())
    versions = {source: tag.removeprefix("v") for source, tag in zip(sources, tags, strict=True)}
    monkeypatch.setattr(
        regression_script, "_integration_version", lambda path: versions.get(path, "3.0.0")
    )

    assert regression_script.main() == 0
    repo_root = Path(__file__).resolve().parents[2]
    assert extract.call_args_list == [
        call(repo_root, source, tag) for source, tag in zip(sources, tags, strict=True)
    ]
    assert [entry.kwargs.get("integration_root") for entry in build.call_args_list] == [
        *sources,
        None,
    ]
    assert [entry.args[:2] for entry in run_profile.call_args_list[:3]] == [
        (tmp_path / "upgrade-1" / "lived-config", "upgrade"),
        (tmp_path / "upgrade-2" / "lived-config", "upgrade"),
        (tmp_path / "fresh", "fresh"),
    ]


@pytest.mark.parametrize(
    ("profile", "extra_flags", "expected_tags", "expected_builds", "expected_runs"),
    [
        ("upgrade", ["--upgrade-from", "v3.0.0"], ("v3.0.0",), [True], ["upgrade"]),
        ("fresh", [], (), [], ["fresh"]),
        ("lived", [], (), [False], ["lived", "outage", "recovery"]),
    ],
)
def test_profile_runs_single_branch(
    regression_script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    extra_flags: list[str],
    expected_tags: tuple[str, ...],
    expected_builds: list[bool],
    expected_runs: list[str],
) -> None:
    def build_profile(repo_root, output, *args, integration_root=None):
        config_dir = output / "lived-config"
        config_dir.mkdir(exist_ok=True)
        return config_dir, {}, {}

    sources = [tmp_path / f"source-{i}" for i in range(1, len(expected_tags) + 1)]
    extract = Mock(side_effect=sources)
    build = Mock(side_effect=build_profile)
    run_profile = Mock()
    monkeypatch.setattr(
        sys,
        "argv",
        ["ha_docker_regression.py", "--profile", profile, "--workers", "1", *extra_flags],
    )
    monkeypatch.setattr(regression_script.tempfile, "mkdtemp", lambda **kwargs: str(tmp_path))
    monkeypatch.setattr(regression_script, "_run", Mock(return_value=SimpleNamespace(returncode=0)))
    monkeypatch.setattr(regression_script, "_extract_tagged_integration", extract)
    monkeypatch.setattr(regression_script, "_build_lived_profile", build)
    monkeypatch.setattr(regression_script, "_run_profile", run_profile)
    for function in (
        "_replace_integration",
        "_copy_probe",
        "_copy_integration",
        "_restore_config_ownership",
        "_assert_persisted_profile",
        "_assert_aged_profile",
        "_checkpoint_recorder_database",
        "_write_ha_config",
    ):
        monkeypatch.setattr(regression_script, function, Mock())
    monkeypatch.setattr(regression_script, "_integration_version", lambda path: "3.0.0")

    assert regression_script.main() == 0
    assert [entry.args[2] for entry in extract.call_args_list] == list(expected_tags)
    assert [entry.kwargs.get("integration_root") is not None for entry in build.call_args_list] == (
        expected_builds
    )
    assert [entry.args[1] for entry in run_profile.call_args_list] == expected_runs
