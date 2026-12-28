from pathlib import Path

import pytest
from ebb._engine import Replay
from ebb.cli import main
from ebb.events import run_event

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
