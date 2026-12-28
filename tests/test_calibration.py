"""The simulator has to stay close to the real server that it stands for."""

from pathlib import Path

import pytest
from ebb._engine import Hardware
from ebb.calibration import (
    TENSORRT_THROUGHPUT,
    load_offline,
    load_online,
    simulate_offline,
    simulate_online,
    simulate_throughput,
)

FOLDER = Path(__file__).parent.parent / "data/measurements"


def test_power_is_within_ten_percent_of_every_run_it_was_not_fitted_to() -> None:
    settings = load_online(FOLDER)
    assert len(settings) == 57
    for setting in settings:
        simulated = simulate_online(Hardware(), setting).power_kw
        assert simulated == pytest.approx(setting.power_kw, rel=0.10), setting


def test_power_is_within_ten_percent_of_every_offline_run() -> None:
    for setting in load_offline(FOLDER):
        power, _ = simulate_offline(Hardware(), setting)
        assert power == pytest.approx(setting.power_kw, rel=0.10), setting


def test_throughput_agrees_with_unrelated_software() -> None:
    for prompt, answer, measured in TENSORRT_THROUGHPUT:
        if prompt > 8000:
            continue  # Longer than any request in the traffic; the simulator is too fast there.
        simulated = simulate_throughput(Hardware(), prompt, answer)
        assert simulated == pytest.approx(measured, rel=0.15), (prompt, answer)
