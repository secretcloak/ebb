import numpy as np
import pytest
from ebb._engine import FleetConfig
from ebb.forecast import DAY, STEP, Load
from ebb.promise import HOUR, PowerModel, PromiseEngine, Service, conformal_limit, windows_needed

MONDAY = 1_715_558_400  # 13 May 2024, 00:00 UTC.
MIX = (0.5, 0.25, 0.25)


def engine(days: int, noise: float, seed: int = 0, real: float = 1.02) -> PromiseEngine:
    """A service with a daily rhythm. The fleet really holds ``real`` times what the model says."""
    rng = np.random.default_rng(seed)
    steps = np.arange(days * DAY)
    rhythm = 9000 * (1 - 0.4 * np.cos(2 * np.pi * steps / DAY))
    requests = rhythm * np.exp(noise * rng.standard_normal(len(steps)))
    service = Service(MIX, Load(MONDAY, requests, 2000 * requests, 100 * requests))
    model = PowerModel(FleetConfig())
    _, lowest = model.watts([service])
    return PromiseEngine(model, [service], real * lowest, MONDAY)


def test_the_limit_covers_the_chosen_share_of_new_scores() -> None:
    rng = np.random.default_rng(1)
    for confidence in (0.8, 0.95):
        held = [
            draws[-1] <= (conformal_limit(draws[:-1].tolist(), confidence) or np.inf)
            for draws in rng.lognormal(size=(4000, 60))
        ]
        assert confidence - 0.012 < np.mean(held) < confidence + 0.03


def test_confidence_needs_enough_evidence() -> None:
    assert windows_needed(0.95) == 19
    assert conformal_limit([1.0] * 18, 0.95) is None
    assert conformal_limit([1.0] * 18 + [2.0], 0.95) == 2.0
    assert windows_needed(0.99) == 99


def test_nothing_is_promised_without_a_past() -> None:
    made = engine(4, 0.02)
    assert made.promise(MONDAY + 30 * HOUR, HOUR) is None
    assert made.promise(MONDAY + 60 * HOUR, HOUR) is not None


def test_a_promise_offers_a_cut_and_covers_what_the_fleet_can_hold() -> None:
    made = engine(4, 0.02)
    kept = []
    for hour in range(48, 92):
        promise = made.promise(MONDAY + hour * HOUR, 2 * HOUR)
        assert promise is not None
        assert promise.start == promise.made_at + HOUR
        assert 0.1 * promise.usual_watts < promise.cut < 0.6 * promise.usual_watts
        assert promise.margin > 0.01  # It has learned that the model is 2% too hopeful.
        kept.append(made.lowest_level(promise.start, promise.seconds) <= promise.watts)
    assert np.mean(kept) >= 0.9


def test_a_wilder_past_makes_smaller_promises() -> None:
    now = MONDAY + 80 * HOUR
    calm, wild = (engine(4, noise).promise(now, HOUR) for noise in (0.01, 0.15))
    assert calm is not None
    assert wild is None or wild.margin > calm.margin


def test_a_promise_uses_only_the_past() -> None:
    now = MONDAY + 60 * HOUR
    before = engine(4, 0.02)
    after = engine(4, 0.02)
    after._held[(now - MONDAY) // STEP :] = 1e9
    after._services[0].load.requests[(now - MONDAY) // STEP :] = 0
    assert before.promise(now, HOUR) == after.promise(now, HOUR)


def test_bad_questions_are_refused() -> None:
    made = engine(3, 0.02)
    with pytest.raises(ValueError, match="on the hour"):
        made.promise(MONDAY + 50 * HOUR + 60, HOUR)
    with pytest.raises(ValueError, match="between 0 and 1"):
        made.promise(MONDAY + 50 * HOUR, HOUR, confidence=95)
