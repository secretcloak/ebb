import math

import numpy as np
import pytest
from ebb._engine import Bid, FleetConfig, divide
from ebb.forecast import DAY, STEP, Load
from ebb.pool import Member, Pool, weighted_limit
from ebb.promise import HOUR, PowerModel, PromiseEngine, Service, conformal_limit

MONDAY = 1_715_558_400  # 13 May 2024, 00:00 UTC.


def member(seed: int, behind: int = 0, noise: float = 0.04) -> Member:
    """A site whose errors have nothing to do with those of the others."""
    rng = np.random.default_rng(seed)
    steps = np.arange(4 * DAY)
    requests = 9000 * (1 - 0.4 * np.cos(2 * np.pi * steps / DAY))
    service = Service((0.5, 0.25, 0.25), Load(MONDAY, requests, 2000 * requests, 100 * requests))
    model = PowerModel(FleetConfig())
    usual, lowest = model.watts([service])
    # Every hour is a little better or worse than the model says.
    luck = np.repeat(np.exp(noise * rng.standard_normal(4 * 24)), HOUR // STEP)
    return Member(PromiseEngine(model, [service], luck * lowest, MONDAY), usual, MONDAY, behind)


def test_without_weights_the_limit_is_the_usual_one() -> None:
    scores = np.random.default_rng(1).lognormal(size=60)
    for confidence in (0.5, 0.9, 0.95):
        limit = weighted_limit(scores, np.ones(60), 60, confidence)
        assert limit == conformal_limit(scores.tolist(), confidence)
    assert math.isinf(weighted_limit(scores[:18], np.ones(18), 18, 0.95))


def test_a_rare_failure_counts_only_if_it_is_not_rare_enough() -> None:
    scores = np.tile([1.0, 2.0], 99)
    assert weighted_limit(scores, np.tile([0.97, 0.03], 99), 99, 0.95) == 1.0
    assert weighted_limit(scores, np.tile([0.94, 0.06], 99), 99, 0.95) == 2.0


def test_together_sites_promise_more_and_keep_it() -> None:
    members = [member(seed, behind=seed * HOUR) for seed in range(4)]
    pool = Pool(members)
    alone = [Pool([one]) for one in members]
    together, separate, kept = 0.0, 0.0, []
    for hour in range(56, 90):
        now = MONDAY + hour * HOUR
        promise = pool.promise(now, HOUR)
        single = [one.promise(now, HOUR) for one in alone]
        assert promise is not None
        together += promise.cut
        separate += sum(p.cut for p in single if p)
        kept.append(pool.level(promise.start, HOUR) <= promise.watts)
    assert together > 1.05 * separate
    assert np.mean(kept) >= 0.9


def test_a_promise_can_hold_without_any_one_site() -> None:
    members = [member(seed) for seed in range(4)]
    now = MONDAY + 80 * HOUR
    usual = Pool(members).promise(now, HOUR)
    pool = Pool(members, spare=1)
    careful = pool.promise(now, HOUR)
    assert usual is not None
    assert careful is not None
    assert 0 < careful.cut < 0.8 * usual.cut
    assert max(pool.level(careful.start, HOUR, (i,)) for i in range(4)) <= 1.02 * careful.watts
    # A site alone has nobody to make up for it, and cannot promise anything.
    assert Pool(members[:1], failing=0.05).promise(now, HOUR) is None
    with pytest.raises(ValueError, match="always fail"):
        Pool(members[:1], spare=1)


def test_two_failures_are_as_likely_as_they_should_be() -> None:
    pool = Pool([member(0)] * 3, failing=0.1)
    possible = dict(pool.failures())
    assert possible[()] == pytest.approx(0.9**3)
    assert possible[(0, 2)] == pytest.approx(0.1**2 * 0.9)
    assert sum(possible.values()) == pytest.approx(1 - 0.1**3)


def test_the_cheapest_site_gives_first() -> None:
    division = divide(150, [[Bid(100, 0), Bid(50, 10)], [Bid(100, 0), Bid(50, 100)]])
    assert division.watts == pytest.approx([50, 100])
    assert division.price == pytest.approx(0.2)
