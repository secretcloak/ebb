from pathlib import Path

import pytest
from ebb._engine import Replay, TrainingJobConfig
from ebb.cli import main
from ebb.events import hold_lowest, run_event

REPLAY = Path(__file__).parent.parent / "data/replays/azure-2024.ebbr"


def test_a_quarter_less_power_on_real_traffic() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    result = run_event(replay, replay.common_start + 14 * 3600, 0.25, 10, 15)
    assert result.kept
    assert result.shortfall == 0
    assert result.urgent_total <= 1.3
    assert result.urgent_first_token <= 1.3
    assert result.held > 0
    assert result.recovered_after is not None
    assert result.highest_minute_after <= 1.02 * result.highest_minute_after_twin


def test_a_cut_that_is_too_deep_is_not_kept_and_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["event", "--cut", "70%", "--minutes", "6", "--replay", str(REPLAY)])
    assert code == 3
    printed = capsys.readouterr().out
    assert "out of reach" in printed
    assert "not kept" in printed


def test_the_deepest_cut_is_as_deep_as_an_impossible_event() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    start = replay.common_start + 14 * 3600
    lowest = hold_lowest(replay, start, 600, 300)
    # Servers only sleep in events that last long enough, so this one has to.
    impossible = run_event(replay, start, 0.8, 25, 0)
    assert lowest.shape == (2,)
    assert lowest.mean() == pytest.approx(impossible.power[300:600].mean(), rel=0.02)


def test_the_target_can_be_a_promised_level() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    start = replay.common_start + 14 * 3600
    result = run_event(replay, start, None, 10, 0, watts=480_000)
    assert result.target == 480_000
    assert result.kept
    with pytest.raises(ValueError, match="either a cut or a level"):
        run_event(replay, start, 0.2, watts=480_000)
    with pytest.raises(ValueError, match="either a cut or a level"):
        run_event(replay, start)


def test_training_jobs_make_a_deep_cut_possible_and_lose_no_work() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    start = replay.common_start + 62 * 3600 + 1800  # Requests alone cannot give up 25% here.
    result = run_event(replay, start, 0.4, 10, 5, training=[TrainingJobConfig()] * 2)
    assert result.kept
    assert result.shortfall == 0
    assert result.urgent_total <= 1.1
    assert all(570 <= delay <= 660 for delay in result.training_delay)
    assert result.repeated_steps == [0, 0]


def test_the_command_says_what_an_event_costs_training(capsys: pytest.CaptureFixture[str]) -> None:
    command = ["event", "--cut", "30%", "--minutes", "6", "--training", "1", "--replay"]
    assert main([*command, str(REPLAY)]) == 0
    printed = capsys.readouterr().out
    assert "1,000 GPUs that answer and 512 that train" in printed
    assert "training is behind by" in printed
