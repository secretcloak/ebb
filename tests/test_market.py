import numpy as np
import pytest
from ebb._engine import Bid, Payment, clear, lost_at
from ebb.market import best_cut, earned, exaggerate, honest_penalty, offer


def test_an_offer_turns_lost_work_into_money() -> None:
    bids = offer([Bid(1e6, 0), Bid(9e5, 36_000)], 3)
    assert bids[1].watts == 9e5
    assert bids[1].lost == pytest.approx(30)
    assert lost_at(9.5e5, bids) == pytest.approx(15)


@pytest.mark.parametrize("confidence", [0.5, 0.8, 0.9, 0.95])
def test_the_honest_penalty_makes_the_honest_promise_the_best_one(confidence: float) -> None:
    possible = np.random.default_rng(4).normal(300, 40, 20_000).tolist()
    cut = best_cut(possible[:2_000], honest_penalty(confidence))
    assert np.mean(np.array(possible) >= cut) == pytest.approx(confidence, abs=0.02)


def test_a_small_penalty_makes_a_site_promise_whatever_a_test_allows() -> None:
    possible = [100.0, 200.0, 300.0, 400.0]
    assert best_cut(possible, 0.5) == 400
    assert earned(400, possible, 0.5) == pytest.approx(400 - 0.5 * 150)
    assert best_cut(possible, 100) == 100


def test_who_asks_for_too_much_gains_only_with_one_price_for_all() -> None:
    truth = [
        [Bid(100, 0), Bid(60, 40)],
        [Bid(100, 0), Bid(60, 60)],
        [Bid(100, 0), Bid(60, 200)],
    ]

    def gain(factor: float, payment: Payment) -> float:
        return exaggerate(truth, [1], factor, 70, 8, payment).gain

    assert gain(3, Payment.ONE_PRICE) > gain(1, Payment.ONE_PRICE) + 1
    for factor in (0.5, 0.9, 1.1, 3, 10):
        assert gain(factor, Payment.HARM) <= gain(1, Payment.HARM) + 1e-9
    assert clear(70, truth, 8, Payment.HARM).cost == pytest.approx(40 + 45)
