"""Protect KPI decisions from missing evidence and misleading percentage changes."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.osservaprezzi_carburanti import data_helpers


@pytest.fixture
def kpi_probe(monkeypatch, request):
    """Load the probe with the Home Assistant stubs used by the unit suite."""
    if getattr(request, "param", False):
        monkeypatch.delattr(data_helpers, "fuel_unit")
    monkeypatch.setattr(
        sys.modules["homeassistant.config_entries"], "SOURCE_USER", "user", raising=False
    )
    for name in ("EVENT_HOMEASSISTANT_STARTED", "EVENT_STATE_CHANGED", "__version__"):
        monkeypatch.setattr(sys.modules["homeassistant.const"], name, name, raising=False)
    entity_component = ModuleType("homeassistant.helpers.entity_component")
    monkeypatch.setattr(entity_component, "DATA_INSTANCES", "entity_components", raising=False)
    monkeypatch.setitem(sys.modules, entity_component.__name__, entity_component)
    path = Path(__file__).parents[2] / "scripts" / "ha_kpi_probe.py"
    spec = importlib.util.spec_from_file_location("ha_kpi_probe", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("kpi_probe", "expected_unit", "mode_attribute", "mode_value", "wrong_mode_value"),
    [
        pytest.param(True, "€/L", "is_self_service", True, False, id="v2"),
        pytest.param(False, "€/kg", "service_mode", "self", "served", id="v3"),
    ],
    indirect=["kpi_probe"],
)
def test_kpi_fuel_check_supports_baseline_and_candidate(
    kpi_probe, expected_unit, mode_attribute, mode_value, wrong_mode_value, monkeypatch
):
    unique_id = "1_Metano_self"
    monkeypatch.setattr(kpi_probe, "_identities", lambda hass: {unique_id: "sensor.methane"})
    price_date = "2026-11-29T12:00:00+00:00"
    state = SimpleNamespace(
        state="1.40",
        attributes={
            "unit_of_measurement": expected_unit,
            mode_attribute: mode_value,
            "last_update": price_date,
        },
    )
    hass = SimpleNamespace(states={"sensor.methane": state})
    stations = {
        "1": {"fuels": [{"name": "Metano", "price": 1.4, "isSelf": True, "insertDate": price_date}]}
    }

    assert kpi_probe._fuel_errors(hass, stations) == []
    state.attributes[mode_attribute] = wrong_mode_value
    assert kpi_probe._fuel_errors(hass, stations) == [unique_id]
    state.attributes[mode_attribute] = mode_value
    state.attributes["unit_of_measurement"] = "wrong"
    assert kpi_probe._fuel_errors(hass, stations) == [unique_id]


def test_kpi_tracks_sensor_and_csv_one_shot_timers(kpi_probe, monkeypatch):
    csv_cancel = Mock()
    sensor_schedule = Mock()
    csv_schedule = Mock(return_value=csv_cancel)
    monkeypatch.setattr(kpi_probe, "integration", SimpleNamespace())
    monkeypatch.setattr(kpi_probe, "entity", SimpleNamespace())
    monkeypatch.setattr(
        kpi_probe, "sensor", SimpleNamespace(async_track_point_in_utc_time=sensor_schedule)
    )
    monkeypatch.setattr(kpi_probe, "csv_manager", SimpleNamespace(async_call_later=csv_schedule))
    kpi_probe._instrument_timers()
    hass, point = object(), object()
    sensor_action, csv_action = Mock(), AsyncMock()

    kpi_probe.sensor.async_track_point_in_utc_time(hass, sensor_action, point)
    kpi_probe.csv_manager.async_call_later(hass, 30, csv_action)
    assert kpi_probe._scheduled() == 2

    sensor_schedule.call_args.args[1](point)
    sensor_action.assert_called_once_with(point)
    asyncio.run(csv_schedule.call_args.args[2](point))
    csv_action.assert_awaited_once_with(point)
    assert kpi_probe._scheduled() == 0

    cancel_csv = kpi_probe.csv_manager.async_call_later(hass, 30, csv_action)
    assert kpi_probe._scheduled() == 1
    cancel_csv()
    csv_cancel.assert_called_once_with()
    assert kpi_probe._scheduled() == 0


@pytest.fixture(scope="module")
def benchmark():
    """Load the standalone runner without launching any containers."""
    path = Path(__file__).parents[2] / "scripts/benchmark_release.py"
    spec = importlib.util.spec_from_file_location("benchmark_release", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_missing_metrics_are_not_zero(benchmark):
    rows = benchmark.compare(
        [
            {"role": "baseline", "result": {"registry_cache_bytes": 100}},
            {"role": "candidate", "result": {}},
        ]
    )
    assert all(row["status"] == "not_measured" for row in rows)
    assert benchmark.metric_value({"x": {"y": 0}}, "x.y") == 0
    assert benchmark.metric_value({"x": {"y": None}}, "x.y") is None


def test_flags_require_absolute_relative_and_noise_thresholds(benchmark):
    def row(old, new):
        results = [{"role": "baseline", "result": {"setup_to_entities_ms": v}} for v in old]
        results += [{"role": "candidate", "result": {"setup_to_entities_ms": v}} for v in new]
        return benchmark.compare(results)[0]

    assert row([10, 10], [15, 15])["status"] == "within_guardrail"
    assert row([100, 200], [170, 170])["status"] == "within_guardrail"
    assert row([100, 101], [200, 201])["status"] == "investigate"
    assert row([100, 100], [70, 70])["delta_percent"] == -30


def test_log_errors_detect_frame_warnings_and_tracebacks(benchmark):
    quoted = "Detected that custom integration 'osservaprezzi_carburanti' calls a deprecated API"
    unquoted = "Detected that custom integration osservaprezzi_carburanti calls a deprecated API"
    traceback = "Traceback (most recent call last):"
    lines = [
        "Detected that custom integration osservaprezzi_carburanti_other calls a deprecated API",
        "Detected that custom integration another_integration calls a deprecated API",
        quoted,
        unquoted,
        traceback,
    ]
    assert benchmark._log_errors("\n".join(lines)) == [quoted, unquoted, traceback]
    assert benchmark._log_errors("Home Assistant started") == []


@pytest.mark.parametrize("role", ["baseline", "candidate", "upgrade"])
def test_log_errors_guardrail_gates_candidate_and_upgrade(benchmark, role):
    result = {"log_errors": ["Traceback (most recent call last):"]}
    failures = benchmark.guardrails(result, 2, 4, 1, role=role)
    assert ("log_errors" in failures) == (role != "baseline")
    result["log_errors"] = []
    assert "log_errors" not in benchmark.guardrails(result, 2, 4, 1, role=role)


def test_correctness_guardrails_do_not_accept_hidden_cache_success(benchmark):
    result = {
        "fuel_availability_end_fraction": 1,
        "refresh_station_requests": 8,
        "refresh_csv_requests": 0,
        "refresh_successful_network_requests": 8,
        "fuel_availability_samples": {"refresh": {"fraction": 1}, "idle": {"fraction": 1}},
        "csv_304_count": 2,
        "csv_conditional_bytes": 0,
        "listeners_after_reloads": [12, 12],
        "timers_after_reloads": [4, 4],
        "fuel_mismatches": [],
        "identity_changes_after_reload": 0,
        "identity_changes_from_persisted": 0,
        "tasks_after_unload": [],
        "timers_after_unload": 0,
        "listeners_after_unload": 0,
    }
    assert benchmark.guardrails(result, 2, 4, 1) == []
    result["refresh_successful_network_requests"] = 0
    result["fuel_mismatches"] = ["54233_Benzina_self"]
    result["listeners_after_reloads"] = [12, 14]
    failures = benchmark.guardrails(result, 2, 4, 1)
    assert "fuel_mismatches" in failures
    assert "listener_growth" in failures
    assert "refresh_successful_network_requests" in failures


@pytest.mark.parametrize(
    ("key", "growth_failure"),
    [("listeners_after_reloads", "listener_growth"), ("timers_after_reloads", "timer_growth")],
)
def test_reload_guardrails_require_observations_and_reject_growth(benchmark, key, growth_failure):
    missing_failure = f"missing_{key}"
    assert missing_failure in benchmark.guardrails({}, 2, 4, 1)
    assert missing_failure in benchmark.guardrails({key: [4]}, 2, 4, 1)
    assert growth_failure in benchmark.guardrails({key: [4, 5]}, 2, 4, 1)


def test_snapshot_reuse_verifies_actual_bytes(benchmark, tmp_path):
    import hashlib
    import json

    (tmp_path / "registry.csv").write_bytes(b"first")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {"station_ids": ["1"], "sha256": {"registry.csv": hashlib.sha256(b"first").hexdigest()}}
        )
    )
    assert benchmark.capture_inputs(tmp_path, ["1"])["station_ids"] == ["1"]
    (tmp_path / "registry.csv").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Snapshot hash mismatch"):
        benchmark.capture_inputs(tmp_path, ["1"])


def test_independent_source_coverage_and_freshness(benchmark, tmp_path):
    import json

    (tmp_path / "registry.csv").write_text(
        "2026-10-06\n"
        "idImpianto;Latitudine;Longitudine\n"
        "1;41,9;12,5\n"
        "1;41.9;12.5\n"
        "2;nan;12.5\n"
        "3;91;12.5\n"
    )
    (tmp_path / "stations.json").write_text(
        json.dumps(
            {
                "1": {
                    "fuels": [
                        {"insertDate": "2026-10-05T00:00:00Z"},
                        {"insertDate": "2026-10-06T20:00:00Z"},
                    ]
                },
                "2": {"fuels": [{}, {"insertDate": None}, {"insertDate": "2026-10-06T00:00:00"}]},
            }
        )
    )
    quality = benchmark.input_quality(tmp_path, "2026-10-07T00:00:00+00:00")
    assert quality["registry_rows"] == 4
    assert quality["distinct_station_ids"] == 3
    assert quality["duplicate_ids"] == 1
    assert quality["usable_station_ids"] == 1
    assert quality["invalid_coordinate_or_id_rows"] == 2
    assert quality["price_ages_hours_at_capture"]["1"] == [48, 4]
    assert quality["price_ages_hours_at_capture"]["2"] == []
    assert quality["source_prices_older_than_24h"] == 1
    assert quality["unknown_price_timestamps"] == 3
    assert quality["fuel_count"] == 5


def test_memory_growth_uses_observed_samples_and_preserves_missingness(benchmark):
    result = {"rss_after_refresh_mib": [300, 310], "rss_after_reload_mib": [310, 311, 312]}
    benchmark.add_memory_metrics(result)
    assert result["rss_steady_mib"] == 310
    assert result["rss_reload_growth_mib"] == 2
    missing = {}
    benchmark.add_memory_metrics(missing)
    assert missing == {"rss_steady_mib": None, "rss_reload_growth_mib": None}


def test_negative_memory_growth_has_no_misleading_percentage(benchmark):
    rows = benchmark.compare(
        [
            {"role": "baseline", "result": {"rss_reload_growth_mib": -1}},
            {"role": "candidate", "result": {"rss_reload_growth_mib": 1}},
        ]
    )
    growth = next(row for row in rows if row["metric"] == "rss_reload_growth_mib")
    assert growth["delta"] == 2
    assert growth["delta_percent"] is None


def test_recorder_comparison_matches_unique_ids_across_fresh_names(benchmark):
    report = {
        "runs": [
            {
                "result": {
                    "identities": {"shared": "sensor.old"},
                    "recorder_rows_by_entity": {"sensor.old": 10},
                }
            },
            {
                "result": {
                    "identities": {"shared": "sensor.new", "added": "button.new"},
                    "recorder_rows_by_entity": {"sensor.new": 11, "button.new": 50},
                }
            },
        ]
    }
    benchmark.add_entity_scope_metrics(report)
    assert report["common_entity_count"] == 1
    assert [run["result"]["recorder_rows_common_entities"] for run in report["runs"]] == [10, 11]


def test_baseline_cache_key_changes_when_inputs_change(benchmark):
    base = {
        "baseline_source_sha256": "aaa",
        "image_id": "sha256:img1",
        "probe_sha256": "bbb",
        "station_ids": ["54233"],
        "rounds": 1,
        "repeats": 5,
        "reloads": 3,
        "idle_seconds": 15,
        "cpus": 2.0,
        "memory": "1g",
    }
    key = benchmark.baseline_cache_key(**base)
    assert key == benchmark.baseline_cache_key(**base)
    assert len(key) == 16
    assert benchmark.baseline_cache_key(**{**base, "image_id": "sha256:img2"}) != key
    assert benchmark.baseline_cache_key(**{**base, "probe_sha256": "ccc"}) != key
    assert benchmark.baseline_cache_key(**{**base, "idle_seconds": 60}) != key


def test_baseline_cache_roundtrip_expiry_and_guardrail_skip(benchmark, tmp_path):
    import hashlib
    import json
    from datetime import UTC, datetime, timedelta

    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir()
    (inputs_dir / "registry.csv").write_bytes(b"csv-bytes")
    (inputs_dir / "stations.json").write_bytes(b"{}")
    (inputs_dir / "manifest.json").write_text(
        json.dumps(
            {
                "captured_at": datetime.now(UTC).isoformat(),
                "station_ids": ["54233"],
                "sha256": {
                    "registry.csv": hashlib.sha256(b"csv-bytes").hexdigest(),
                    "stations.json": hashlib.sha256(b"{}").hexdigest(),
                },
            }
        ),
        encoding="utf-8",
    )
    profile_dir = tmp_path / "round-1-baseline"
    (profile_dir / ".storage").mkdir(parents=True)
    (profile_dir / ".storage/core.config_entries").write_text("{}", encoding="utf-8")
    (profile_dir / "home-assistant_v2.db").write_bytes(b"sqlite")

    cache_entry = tmp_path / "cache" / "abc123"
    runs = [{"role": "baseline", "round": 1, "result": {"setup_to_entities_ms": 120}}]

    # Failing baseline guardrails must never populate the cache.
    benchmark.save_baseline_cache(
        cache_entry,
        runs=runs,
        guardrail_failures={"round-1-baseline": ["fuel_mismatches"]},
        inputs_dir=inputs_dir,
        round_1_profile=profile_dir,
    )
    assert not cache_entry.exists()

    # Passing baseline populates the cache and loads cleanly.
    benchmark.save_baseline_cache(
        cache_entry,
        runs=runs,
        guardrail_failures={"round-1-baseline": []},
        inputs_dir=inputs_dir,
        round_1_profile=profile_dir,
    )
    loaded = benchmark.load_baseline_cache(
        cache_entry, max_age_days=7, station_ids=["54233"], rounds=1
    )
    assert loaded is not None
    assert loaded["runs"] == runs

    # Mismatched rounds or corrupted snapshot invalidates the cache.
    assert (
        benchmark.load_baseline_cache(cache_entry, max_age_days=7, station_ids=["54233"], rounds=2)
        is None
    )
    meta_path = cache_entry / "cache.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["created_at"] = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert (
        benchmark.load_baseline_cache(cache_entry, max_age_days=7, station_ids=["54233"], rounds=1)
        is None
    )


def test_registry_guardrails_allow_parser_recovery_and_reject_inconsistency(benchmark):
    quality = {"registry_rows": 23995, "physical_data_rows": 24029, "usable_station_ids": 23875}
    runs = [
        {
            "role": "baseline",
            "result": {"registry_station_count": 23875, "registry_content_sha256": "base_sha"},
        },
        {
            "role": "candidate",
            "result": {"registry_station_count": 24025, "registry_content_sha256": "cand_sha"},
        },
    ]
    upgraded = {"registry_station_count": 23875, "registry_content_sha256": "base_sha"}

    failures, summary = benchmark.registry_guardrails(runs, upgraded, quality)
    assert failures == []
    assert summary["station_count_delta"] == 150
    assert summary["content_changed_vs_baseline"] is True

    # Dropping below usable_station_ids must still fail coverage.
    dropped_runs = [
        runs[0],
        {
            "role": "candidate",
            "result": {"registry_station_count": 23800, "registry_content_sha256": "cand_sha"},
        },
    ]
    dropped_failures, _ = benchmark.registry_guardrails(dropped_runs, upgraded, quality)
    assert "source_registry_coverage" in dropped_failures

    # An upgrade hash matching neither baseline nor candidate must fail consistency.
    bad_upgrade = {"registry_station_count": 23875, "registry_content_sha256": "corrupt_sha"}
    bad_failures, _ = benchmark.registry_guardrails(runs, bad_upgrade, quality)
    assert "decoded_registry_inconsistent" in bad_failures
