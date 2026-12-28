from pathlib import Path

import numpy as np
import pytest
from ebb._engine import Replay
from ebb.forecast import DAY, STEP, Load, is_weekend, recorded_load, same_kind_of_day

REPLAY = Path(__file__).parent.parent / "data/replays/azure-2024.ebbr"
THURSDAY = 1_715_212_800  # 9 May 2024, 00:00 UTC.


def made_up(days: int) -> Load:
    """Working days peak at 200 requests per step and weekends at 40."""
    steps = np.arange(days * DAY)
    shape = 1 - 0.8 * np.cos(2 * np.pi * steps / DAY)
    requests = np.where(is_weekend(THURSDAY + STEP * steps), 20.0, 100.0) * shape
    return Load(THURSDAY, requests, 1000 * requests, 50 * requests)


def test_weekends() -> None:
    days = THURSDAY + 86_400 * np.arange(5)
    assert is_weekend(days).tolist() == [False, False, True, True, False]


def test_a_repeating_week_is_forecast_exactly_from_sunday_into_monday() -> None:
    load = made_up(6)
    now = THURSDAY + 4 * 86_400 - 3600  # Sunday, 23:00.
    forecast = same_kind_of_day(load.until(now), 48)
    actual = load.between(now, now + 48 * STEP)
    assert forecast.start == now
    assert forecast.requests == pytest.approx(actual.requests)
    assert forecast.prompt_tokens == pytest.approx(actual.prompt_tokens)


def test_a_busier_day_raises_the_whole_forecast() -> None:
    load = made_up(2)
    busier = Load(load.start, load.requests.copy(), load.prompt_tokens, load.answer_tokens)
    busier.requests[DAY:] *= 1.5
    now = THURSDAY + 86_400 + 12 * 3600
    forecast = same_kind_of_day(busier.until(now), 24)
    assert forecast.requests == pytest.approx(busier.between(now, now + 24 * STEP).requests)


def test_a_forecast_cannot_see_the_future() -> None:
    load = made_up(4)
    now = THURSDAY + 2 * 86_400
    changed = Load(load.start, load.requests.copy(), load.prompt_tokens, load.answer_tokens)
    changed.requests[2 * DAY :] = 1e9
    one, other = (same_kind_of_day(x.until(now), 60) for x in (load, changed))
    assert np.array_equal(one.requests, other.requests)


def test_too_little_history_is_refused() -> None:
    with pytest.raises(ValueError, match="history"):
        same_kind_of_day(made_up(1), 12)


def test_errors_on_real_traffic_stay_small() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    for service, most in zip(replay.services, (0.18, 0.12), strict=True):
        load = recorded_load(service, replay.bin_seconds)
        errors = []
        for hour in range(25, 162, 2):
            now = load.start + 3600 * hour
            forecast = same_kind_of_day(load.until(now), 60)
            actual = load.between(now, now + 60 * STEP).requests
            errors.append(np.abs(forecast.requests - actual).mean() / actual.mean())
        assert np.mean(errors) < most
