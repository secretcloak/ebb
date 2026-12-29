"""The command that makes every published result again, experiments/reproduce.py."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="module")
def reproduce() -> ModuleType:
    spec = importlib.util.spec_from_file_location("reproduce", ROOT / "experiments/reproduce.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["reproduce"] = module
    spec.loader.exec_module(module)
    return module


def test_every_published_result_is_made_by_an_experiment(reproduce: ModuleType) -> None:
    made = {ROOT / path for e in reproduce.EXPERIMENTS for path in e.files.values()}
    made |= {ROOT / e.prints for e in reproduce.EXPERIMENTS if e.prints}
    results, twin = ROOT / "data/results", ROOT / "data/twin"
    published = {*results.glob("*.csv"), *results.glob("printed/*"), *twin.glob("*.csv")}
    published |= set((ROOT / "benchmark/results").glob("*/*.json"))
    # These run in real time or on random numbers that are not ours; their documents say how.
    apart = {results / "gateway-event-power.csv", results / "learned-events.csv"}
    assert made == published - apart


def test_a_changed_digit_is_noticed_and_measured(reproduce: ModuleType, tmp_path: Path) -> None:
    ours, published = tmp_path / "ours.csv", tmp_path / "published.csv"
    published.write_text("event,kw\n1,100\n2,200\n")
    ours.write_text("event,kw\n1,100\n2,200\n")
    assert reproduce.difference(ours, published) is None
    ours.write_text("event,kw\n1,100\n2,201\n")
    assert reproduce.difference(ours, published) == "1 of 3 lines, by up to 0.005 of the value"
    ours.write_text("event,kw\n1,100\n")
    assert reproduce.difference(ours, published) == "1 of 3 lines, first in line 3"
    assert reproduce.difference(ours, tmp_path / "none.csv") == "nothing was published"


def test_a_failed_program_is_not_a_result(reproduce: ModuleType, tmp_path: Path) -> None:
    broken = reproduce.Experiment("broken", "", [sys.executable, "-c", "raise SystemExit(3)"])
    assert reproduce.run(broken, tmp_path) == ["stopped with an error (3)"]


def test_the_paper_has_no_number_typed_by_hand_for_the_benchmark() -> None:
    """The scores come from the files, so a new result cannot leave an old one in the paper."""
    text = (ROOT / "docs/paper/ebb.typ").read_text()
    for file in (ROOT / "benchmark/results/cuts").glob("*.json"):
        score = f"{json.loads(file.read_text())['score']:.1f}"
        if score not in ("0.0", "100.0"):
            assert not re.search(rf"(?<![\d.]){re.escape(score)}(?!\d)", text), (file.name, score)
