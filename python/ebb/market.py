"""What a site offers in a market for power cuts, and what it earns there.

The market itself is ``ebb._engine.clear``: it takes the cheapest offers. Two questions remain for
whoever writes the rules. Does a site gain if it asks for more than a cut costs it? And does it gain
if it promises more than it can keep?

The second one has an old answer from another trade, the newsvendor who orders papers before the day
begins. A site gets money for every watt that it promises, and pays a penalty for every watt that is
missing in the end. It earns the most if the probability of missing the last watt is one part of
the penalty: with a penalty of 20 times the pay, 1 in 20, which is a promise with 95% confidence.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ebb._engine import Bid, Payment, clear, lost_at

JOULES_PER_KWH = 3.6e6


def offer(bids: Sequence[Bid], dollars_per_gpu_hour: float) -> list[Bid]:
    """What a site wants to be paid for each level of power, in dollars.

    ``bids`` has the work that it would lose, in seconds of GPU time.
    """
    return [Bid(b.watts, b.lost / 3600 * dollars_per_gpu_hour) for b in bids]


def honest_penalty(confidence: float) -> float:
    """The penalty for a missing watt, in units of the pay for a promised one, that makes a
    promise with this confidence the one that earns the most."""
    if not 0 <= confidence < 1:
        raise ValueError("no penalty makes anybody completely sure")
    return 1 / (1 - confidence)


def best_cut(possible: Sequence[float], penalty: float) -> float:
    """The promise that would have earned the most in the past, in watts.

    ``possible`` has the cut that was possible in each earlier event. A site cannot promise more
    than the largest one, because it has to show in a test that it can do it.
    """
    return max(possible, key=lambda cut: (earned(cut, possible, penalty), -cut))


def earned(cut: float, possible: Sequence[float], penalty: float) -> float:
    """Average earnings with this promise, in units of the pay for one promised watt."""
    missing = np.maximum(0, cut - np.asarray(possible))
    return cut - penalty * float(np.mean(missing))


@dataclass(frozen=True)
class Outcome:
    """What one site gets out of the market if it does not tell the truth."""

    factor: float
    gain: float  # Pay minus what the cut really costs it, in dollars.
    grid_pays: float  # To everybody, and for what comes from elsewhere.


def exaggerate(
    truth: Sequence[Sequence[Bid]],
    sites: Sequence[int],
    factor: float,
    cut: float,
    elsewhere_price: float,
    payment: Payment,
) -> Outcome:
    """Clears the market if some sites ask for ``factor`` times what the cut costs them."""
    offers = [
        [Bid(b.watts, factor * b.lost) for b in bids] if i in sites else list(bids)
        for i, bids in enumerate(truth)
    ]
    result = clear(cut, offers, elsewhere_price, payment)
    gain = 0.0
    for i in sites:
        highest = max(b.watts for b in truth[i])
        gain += result.paid[i] - lost_at(highest - result.cut[i], truth[i])
    return Outcome(factor, gain, sum(result.paid) + result.elsewhere * elsewhere_price)
