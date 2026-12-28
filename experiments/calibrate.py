"""Fit the simulated server to the offline measurements, then test it on the rest.

python experiments/calibrate.py          compare the built-in numbers with the measurements
python experiments/calibrate.py --fit    also fit them again (needs scipy, takes a minute)
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from ebb._engine import Hardware
from ebb.calibration import (
    ANSWER_MEDIANS,
    TENSORRT_THROUGHPUT,
    load_offline,
    load_online,
    simulate_offline,
    simulate_online,
    simulate_throughput,
)

FOLDER = Path(__file__).parent.parent / "data/measurements"
SPEED = ("round_seconds", "seconds_per_running")
POWER = (
    "answering_low_watts",
    "answering_high_watts",
    "answering_midpoint",
    "answering_steepness",
)


def fit(hardware: Hardware) -> dict[str, float]:
    from scipy.optimize import least_squares

    offline = [x for x in load_offline(FOLDER) if x.prompts <= 500]
    online = [x for x in load_online(FOLDER) if x.rate_rps in (10, 20, 30, 40, 60, 100)]

    def set_all(names: tuple[str, ...], values: np.ndarray) -> None:
        for name, value in zip(names, values, strict=True):
            setattr(hardware, name, float(value))

    def speed_error(x: np.ndarray) -> np.ndarray:
        set_all(SPEED, x[:2])
        medians = dict(zip(ANSWER_MEDIANS, x[2:], strict=True))
        errors = [simulate_offline(hardware, s)[1] / s.time_s - 1 for s in offline]
        for s in online:
            result = simulate_online(hardware, s, medians)
            for name in medians:
                errors.append(result.latency_s[name] / getattr(s, f"{name}_latency_s") - 1)
                errors.append(result.ktok_s[name] / getattr(s, f"{name}_ktok_s") - 1)
        return np.array(errors)

    def power_error(x: np.ndarray) -> np.ndarray:
        set_all(POWER, x)
        return np.array([simulate_offline(hardware, s)[0] / s.power_kw - 1 for s in offline])

    settings = {"diff_step": 0.03, "loss": "soft_l1", "f_scale": 0.1}
    speed = least_squares(
        speed_error, [0.017, 5e-5, 150, 200], x_scale=[1e-3, 5e-6, 20, 20], **settings
    )
    set_all(SPEED, speed.x[:2])
    power = least_squares(power_error, [2000, 2800, 130, 2.5], x_scale=[100, 100, 20, 0.5])
    set_all(POWER, power.x)
    names = (*SPEED, *(f"{name} median" for name in ANSWER_MEDIANS), *POWER)
    return dict(zip(names, [*speed.x, *power.x], strict=True))


def report(hardware: Hardware) -> None:
    def line(label: str, errors: list[float]) -> None:
        e = np.array(errors)
        print(f"{label:52}{len(e):4}{np.abs(e).mean():10.1%}{np.abs(e).max():10.1%}")

    print(f"{'':52}{'n':>4}{'mean':>10}{'worst':>10}")
    offline = load_offline(FOLDER)
    fitted = [(s, simulate_offline(hardware, s)) for s in offline if s.prompts <= 500]
    line("power, offline (fitted)", [kw / s.power_kw - 1 for s, (kw, _) in fitted])
    line("time, offline (fitted)", [t / s.time_s - 1 for s, (_, t) in fitted])

    online = [(s, simulate_online(hardware, s)) for s in load_online(FOLDER)]
    line("power, online (not fitted)", [r.power_kw / s.power_kw - 1 for s, r in online])
    names = list(ANSWER_MEDIANS)
    line(
        "latency, online (some fitted)",
        [r.latency_s[n] / getattr(s, f"{n}_latency_s") - 1 for s, r in online for n in names],
    )
    line(
        "throughput, online (some fitted)",
        [r.ktok_s[n] / getattr(s, f"{n}_ktok_s") - 1 for s, r in online for n in names],
    )

    print("\nAnswer tokens per second in TensorRT-LLM (different software, not fitted)")
    print(f"{'prompt, answer tokens':28}{'measured':>10}{'simulated':>11}{'error':>8}")
    for prompt, answer, measured in TENSORRT_THROUGHPUT:
        simulated = simulate_throughput(hardware, prompt, answer)
        label = f"{prompt:,}, {answer:,}"
        print(f"{label:28}{measured:10,.0f}{simulated:11,.0f}{simulated / measured - 1:8.1%}")


if __name__ == "__main__":
    server = Hardware()
    if "--fit" in sys.argv:
        for name, value in fit(server).items():
            print(f"{name:24}{value:.4g}")
        print()
    report(server)
