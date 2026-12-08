"""Tests for cron helper functions."""

from __future__ import annotations

import sys
from datetime import UTC, datetime

import pytest

sys.path.insert(0, ".")

from custom_components.osservaprezzi_carburanti import cron_helper


@pytest.mark.parametrize(
    ("expression", "valid"),
    [
        ("30 8 * * *", True),
        ("0 * * * *", True),
        ("30 7 * * 1-5", True),
        ("not valid", False),
        ("", False),
    ],
)
def test_validate_cron_expression(
    monkeypatch: pytest.MonkeyPatch, expression: str, valid: bool
) -> None:
    monkeypatch.setattr(cron_helper.dt_util, "now", lambda: datetime(2025, 1, 1, tzinfo=UTC))
    assert cron_helper.validate_cron_expression(expression) is valid


def test_get_next_run_time() -> None:
    base = datetime(2025, 3, 15, 10, 0, tzinfo=UTC)
    assert cron_helper.get_next_run_time("30 8 * * *", base) == datetime(
        2025, 3, 16, 8, 30, tzinfo=UTC
    )


def test_get_next_run_time_uses_current_time(monkeypatch: pytest.MonkeyPatch) -> None:
    base = datetime(2025, 1, 1, 8, 30, tzinfo=UTC)
    monkeypatch.setattr(cron_helper.dt_util, "now", lambda: base)

    assert cron_helper.get_next_run_time("0 * * * *") == datetime(2025, 1, 1, 9, tzinfo=UTC)
