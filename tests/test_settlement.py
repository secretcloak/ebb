from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pytest
from ebb.settlement import (
    HOUR,
    Metered,
    customer_baseline,
    monitor_score,
    peak_load_contribution,
    pjm_score,
)

UTC = timezone.utc
MONDAY = int(datetime(2024, 5, 6, tzinfo=UTC).timestamp())
DAY = 24 * HOUR


def weeks(levels: list[float]) -> Metered:
    """Hourly load from a Monday on, flat within each day."""
    return Metered(MONDAY, HOUR, np.repeat(np.array(levels, float), 24))


def test_a_weekday_uses_the_highest_four_of_five_weekdays() -> None:
    usual = weeks([100, 200, 300, 400, 500, 9000, 9000, 1000])
    monday = MONDAY + 7 * DAY + 12 * HOUR
    result = customer_baseline(usual, monday, 2, UTC)
    assert result is not None
    baseline, days = result
    assert days == 4
    # 200 to 500 average 350. The hours before were at 1000, so the baseline moves up to 1000.
    np.testing.assert_allclose(baseline, [1000, 1000])


def test_the_shape_of_the_day_survives_the_adjustment() -> None:
    day = np.full(24, 100.0)
    day[13] = 160
    usual = Metered(MONDAY, HOUR, np.concatenate([day] * 4 + [day + 50]))
    result = customer_baseline(usual, MONDAY + 4 * DAY + 12 * HOUR, 3, UTC, days_wanted=4)
    assert result is not None
    np.testing.assert_allclose(result[0], [150, 210, 150])
    assert customer_baseline(usual, MONDAY + 4 * DAY + 12 * HOUR, 3, UTC) is None


def test_the_hour_just_before_the_event_does_not_count() -> None:
    watts = np.full(5 * 24, 100.0)
    watts[4 * 24 + 11] = 900  # Raising the load after the call would raise the baseline.
    usual = Metered(MONDAY, HOUR, watts)
    result = customer_baseline(usual, MONDAY + 4 * DAY + 12 * HOUR, 1, UTC, days_wanted=4)
    assert result is not None
    np.testing.assert_allclose(result[0], [100])


def test_a_weekend_uses_two_of_three_weekend_days_and_skips_an_idle_one() -> None:
    usual = weeks([1] * 5 + [300, 500] + [1] * 5 + [10, 400])
    result = customer_baseline(usual, MONDAY + 13 * DAY + 12 * HOUR, 1, UTC)
    assert result is not None
    assert result == (pytest.approx([400]), 2)


def test_the_peak_load_is_the_average_of_the_peak_hours() -> None:
    usual = weeks([100, 200])
    peaks = [MONDAY + 17 * HOUR, MONDAY + DAY + 17 * HOUR]
    assert peak_load_contribution(usual, peaks) == 150
    with pytest.raises(ValueError, match="every peak hour"):
        peak_load_contribution(usual, [MONDAY + 2 * DAY])


def test_pjm_credits_a_customer_that_was_low_already() -> None:
    peak, level = 500.0, 400.0
    idle = np.array([420.0, 420.0])  # It always draws this much at night, event or not.
    assert pjm_score(idle, level, peak).share == pytest.approx(0.8)
    assert monitor_score(idle, level, idle).share == 0


def test_only_the_monitor_counts_an_increase() -> None:
    load = np.array([400.0, 700.0])
    baseline = np.array([500.0, 500.0])
    assert pjm_score(load, 400, 500).watts == 50
    assert monitor_score(load, 400, baseline).watts == -50
