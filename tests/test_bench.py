from __future__ import annotations

import dataclasses
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import table
from ebb._engine import Replay
from ebb.bench import promises, run
from ebb.bench.entries import ENTRIES, PROMISES, site_of
from ebb.bench.protocol import EntryError, Function, Json, Orders, Program, describe
from ebb.bench.rivals import RIVALS
from ebb.bench.scenarios import SITES, Scenario, scenarios

ROOT = Path(__file__).parents[1]
BATTERY = Scenario("battery", 0.3, 31.5)


@pytest.fixture(scope="module")
def replay() -> Replay:
    return Replay.parse((ROOT / "data/replays/azure-2024.ebbr").read_bytes())


def test_the_events_never_change() -> None:
    events = scenarios()
    assert len({e.name for e in events}) == len(events) == 54
    assert {e.site for e in events} == set(SITES)
    assert set(scenarios(quick=True)) <= set(events)
    assert len(scenarios(quick=True)) == 6


def test_a_site_can_be_rebuilt_from_its_description() -> None:
    message = describe(BATTERY.config())
    assert "seed" not in message["fleet"]
    assert describe(site_of(message)) == message


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ({"serving": {"urgent_clock": 0.1}}, "urgent_clock has to be a number from 0.4 to 1"),
        ({"serving": {"servers": 3}}, "serving has no 'servers'"),
        ({"serving": {"pooled": 1}}, "pooled has to be true or false"),
        ({"training": [{}]}, "a list of 2 orders"),
        ({"training": [{"cap": float("nan")}, {}]}, "cap has to be a number"),
        ({"training": [{"pause": "yes"}, {}]}, "pause has to be true or false"),
        ({"warmer_kelvin": 40}, "warmer_kelvin has to be a number from 0 to 4"),
        ({"lights": "off"}, "the answer has no 'lights'"),
    ],
)
def test_orders_that_are_not_possible(answer: Json, problem: str) -> None:
    with pytest.raises(EntryError, match=problem):
        Orders(BATTERY.config()).update(answer, 0.4)


def test_what_an_answer_leaves_out_stays() -> None:
    orders = Orders(BATTERY.config())
    orders.update({"training": [{"cap": 400}, {"pause": True}], "warmer_kelvin": 2}, 0.4)
    told = orders.update({"battery": {"cover_above": 1e6}}, 0.4)
    assert told.serving is None
    assert [(job.cap, job.pause) for job in told.training] == [(400, False), (700, True)]
    assert (told.warmer_kelvin, told.battery.cover_above) == (2, 1e6)
    assert orders.update({"battery": {"cover_above": None}}, 0.4).battery.cover_above == np.inf


def test_a_site_without_a_battery() -> None:
    with pytest.raises(EntryError, match="no battery"):
        Orders(Scenario("trains", 0.3, 9).config()).update({"battery": {}}, 0.4)


def test_ebb_keeps_a_limit_and_doing_nothing_does_not(replay: Replay) -> None:
    ebb, agreed, nothing = (
        run.play(replay, BATTERY, lambda first, n=name: Function(ENTRIES[n], first))
        for name in ("planner", "agreed", "nothing")
    )
    # If users agreed to somewhat slower answers, much less has to wait.
    assert agreed.kept
    assert agreed.postponed_gpu_hours < 0.7 * ebb.postponed_gpu_hours
    assert 1.02 < agreed.urgent_slowdown < 1.15
    assert 1.1 < agreed.standard_slowdown < 1.5
    assert ebb.kept
    assert ebb.problem is None
    assert 30 < ebb.score < 100
    assert not nothing.kept
    assert nothing.score == 0
    assert nothing.postponed_gpu_hours == 0
    assert nothing.urgent_slowdown == pytest.approx(1)
    assert nothing.rebound == pytest.approx(1, abs=0.02)


def test_a_program_that_breaks_the_rules_gets_nothing(replay: Replay, tmp_path: Path) -> None:
    def play(code: str) -> run.Outcome:
        script = tmp_path / "entry.py"
        script.write_text(code)
        event = dataclasses.replace(BATTERY, site="answers", cut=0.05)
        return run.play(replay, event, lambda first: Program([sys.executable, str(script)], first))

    greedy = play("print('{}')\nwhile True:\n    input()\n    print('{\"power\": 0}', flush=True)")
    assert greedy.problem == "the answer has no 'power'"
    assert not greedy.kept
    assert greedy.score == 0
    assert play("print('{}')").problem == "the controller stopped"


def test_orders_before_the_event_change_nothing(replay: Replay) -> None:
    def early(_: Json) -> Callable[[Json], Json]:
        return lambda seen: {"serving": {"flexible_per_second": 0}} if not seen["event"] else {}

    event = Scenario("answers", 0.05, 31.5)
    ours = run.play(replay, event, lambda first: Function(early, first))
    nothing = run.play(replay, event, lambda first: Function(ENTRIES["nothing"], first))
    assert ours.baseline_watts == nothing.baseline_watts
    assert ours.postponed_gpu_hours == 0


def records() -> promises.Records:
    """Three days in which a tenth less power can be held than usual."""
    steps = 3 * 288
    load = np.full(steps, 1000.0)
    usual = np.full(steps, 500e3)
    return promises.Records(
        0, usual, 0.9 * usual, [("chat", [0.5, 0.3, 0.2], promises.Load(0, load, load, load))]
    )


def test_a_question_does_not_show_what_comes_later() -> None:
    record = records()
    question = next(promises.questions(record))
    message = question.message(record)
    known = question.now // 300
    assert question.now == 48 * 3600
    assert len(message["lowest_watts"]) == len(message["usual_watts"]) == known
    assert {len(message["services"][0][k]) for k in ("requests", "answer_tokens")} == {known}


@pytest.mark.parametrize(
    ("watts", "score", "kept"),
    [(450e3, 100, 1), (475e3, 50, 1), (449e3, 0, 0), (None, 0, 1), (600e3, 0, 1)],
)
def test_the_score_of_promises(watts: float | None, score: float, kept: float) -> None:
    answers = promises.ask_all(
        records(), lambda _: Function(lambda _: lambda _: {"watts": watts}, {})
    )
    result = promises.summary("a test", answers)
    assert (result["score"], result["kept_share"]) == (score, kept)


def test_a_promise_has_to_be_a_number() -> None:
    record = records()
    with pytest.raises(EntryError, match="above zero or null"):
        promises.judge(record, next(promises.questions(record)), {"watts": "a lot"})


def test_ebb_promises_what_past_errors_allow(replay: Replay) -> None:
    twin = ROOT / "data/twin"
    real = promises.Records.read(replay, twin / "usual-power.csv", twin / "deepest-cut.csv")
    result = promises.summary(
        "Ebb", promises.ask_all(real, lambda first: Function(PROMISES["ebb"], first))
    )
    assert result["kept_share"] >= 0.95
    assert result["score"] > 80


def test_the_published_tables_match_the_results() -> None:
    for path, tables in table.PAGES.items():
        assert table.fill(path.read_text(), tables) == path.read_text()


@pytest.mark.parametrize("name", sorted(RIVALS))
def test_a_rival_keeps_a_small_cut(replay: Replay, name: str) -> None:
    event = Scenario("trains", 0.15, 9)
    outcome = run.play(replay, event, lambda first: Function(ENTRIES[name], first))
    assert outcome.problem is None
    assert outcome.kept
    assert outcome.score > 30
