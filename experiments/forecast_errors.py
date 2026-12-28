"""Compares ways to forecast the next five hours of real traffic.

    pip install -e '.[experiments]'
    python experiments/forecast_errors.py data/replays/azure-2024.ebbr

A forecast is made at every full hour and sees only what came before. The error is the average
distance from what really arrived, as a share of the average that really arrived.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from ebb._engine import Replay
from ebb.forecast import DAY, LEVEL_STEPS, STEP, Load, is_weekend, recorded_load, same_kind_of_day
from sklearn.ensemble import HistGradientBoostingRegressor

AHEAD = 60  # Steps: five hours.
HOUR = 3600 // STEP
FIRST = DAY + HOUR


def level_now(past: Load, steps: int) -> np.ndarray:
    return np.full(steps, past.requests[-LEVEL_STEPS:].mean())


def yesterday(past: Load, steps: int) -> np.ndarray:
    return past.requests[-DAY:][:steps]


def yesterday_scaled(past: Load, steps: int) -> np.ndarray:
    level = past.requests[-LEVEL_STEPS:].mean() / past.requests[-DAY - LEVEL_STEPS : -DAY].mean()
    return yesterday(past, steps) * level


def ebb(past: Load, steps: int) -> np.ndarray:
    return same_kind_of_day(past, steps).requests


SIMPLE = {
    "The level now": level_now,
    "Yesterday": yesterday,
    "Yesterday, scaled": yesterday_scaled,
    "Same kind of day, scaled": ebb,
}


@dataclass
class Case:
    service: str
    now: int
    level: float
    features: np.ndarray
    actual: np.ndarray
    forecasts: dict[str, np.ndarray]


def make_case(name: str, load: Load, now: int) -> Case:
    past = load.until(now)
    actual = load.between(now, now + AHEAD * STEP).requests
    forecasts = {method: f(past, AHEAD) for method, f in SIMPLE.items()}
    level = past.requests[-LEVEL_STEPS:].mean()
    times = now + STEP * np.arange(AHEAD)
    angle = 2 * np.pi * (times % 86_400) / 86_400
    recent = [np.log(level / past.requests[-k - LEVEL_STEPS : -k].mean()) for k in (HOUR, 3 * HOUR)]
    features = np.column_stack(
        [
            np.arange(AHEAD),
            *(np.log(f / level) for method, f in forecasts.items() if method != "The level now"),
            *(np.full(AHEAD, r) for r in recent),
            np.sin(angle),
            np.cos(angle),
            is_weekend(times),
            is_weekend(times - 86_400),
        ]
    )
    return Case(name, now, level, features, actual, forecasts)


def add_trees(cases: list[Case]) -> None:
    """Gradient-boosted trees, trained again every six hours on all that is known by then."""
    models: dict[int, HistGradientBoostingRegressor | None] = {}
    for case in cases:
        trained_at = case.now // 21_600 * 21_600
        if trained_at not in models:
            known = [c for c in cases if c.now + AHEAD * STEP <= trained_at]
            if len(known) < 20:
                models[trained_at] = None
            else:
                model = HistGradientBoostingRegressor(
                    loss="absolute_error",
                    max_iter=150,
                    learning_rate=0.05,
                    max_leaf_nodes=8,
                    min_samples_leaf=100,
                    l2_regularization=5,
                    random_state=0,
                )
                model.fit(
                    np.concatenate([c.features for c in known]),
                    np.concatenate([np.log(c.actual / c.level) for c in known]),
                )
                models[trained_at] = model
        chosen = models[trained_at]
        if chosen is not None:
            case.forecasts["Gradient-boosted trees"] = case.level * np.exp(
                chosen.predict(case.features)
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    replay = Replay.parse(parser.parse_args().replay.read_bytes())
    cases = []
    for service in replay.services:
        load = recorded_load(service, replay.bin_seconds)
        for step in range(FIRST, len(load.requests) - AHEAD + 1, HOUR):
            cases.append(make_case(service.name, load, load.start + STEP * step))
    add_trees(cases)
    # Judge every method on the same forecasts: those made once the trees had data to learn from.
    cases = [case for case in cases if "Gradient-boosted trees" in case.forecasts]

    errors = defaultdict(list)
    for case in cases:
        for method, forecast in case.forecasts.items():
            errors[case.service, method].append(
                np.abs(forecast - case.actual).reshape(-1, HOUR).mean(axis=1) / case.actual.mean()
            )
    print("| Service | Method | 1st hour | 2nd | 3rd | 4th | 5th | All |")
    print("| --- | --- |" + " ---: |" * 6)
    for (service, method), values in sorted(errors.items(), key=lambda item: item[0][0]):
        by_hour = np.mean(values, axis=0)
        cells = " | ".join(f"{x:.1%}" for x in [*by_hour, by_hour.mean()])
        print(f"| {service} | {method} | {cells} |")
    for name in sorted({case.service for case in cases}):
        print(f"\n{name}: {sum(case.service == name for case in cases)} forecasts")


if __name__ == "__main__":
    main()
