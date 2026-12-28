"""The second contest: how much power can be promised an hour ahead, and still be there?

It needs no simulator. A controller gets what a data center would know at that moment and answers
with a level in watts. Whether the site could have stayed below that level is on record.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ebb._engine import Replay
from ebb.bench import VERSION
from ebb.bench.protocol import Entry, EntryError, Json
from ebb.forecast import STEP, Load, Series, recorded_load

HOUR = 3600
CONFIDENCE = 0.95
MINUTES = (30, 60, 120)
FIRST = 48  # Hours of the record that every controller may look at before the first question.


@dataclass(frozen=True)
class Records:
    """Five days of a site with 1,000 GPUs that answer requests, in steps of five minutes."""

    start: int
    usual: Series  # Its power without any event,
    lowest: Series  # and the lowest that it could have held, from a simulation of every moment.
    services: list[tuple[str, list[float], Load]]

    @staticmethod
    def read(replay: Replay, usual: Path, lowest: Path) -> Records:
        series = [np.loadtxt(path, delimiter=",", skiprows=1) for path in (usual, lowest)]
        if not np.array_equal(series[0][:, 0], series[1][:, 0]):
            raise ValueError("the two records are not about the same time")
        services = [
            (s.name, list(s.mix), recorded_load(s, replay.bin_seconds)) for s in replay.services
        ]
        return Records(int(series[0][0, 0]), series[0][:, 1], series[1][:, 1], services)

    @property
    def end(self) -> int:
        return self.start + STEP * len(self.usual)

    def window(self, start: int, seconds: int) -> slice:
        first = (start - self.start) // STEP
        return slice(first, first + seconds // STEP)


@dataclass(frozen=True)
class Question:
    now: int
    seconds: int

    @property
    def start(self) -> int:
        return self.now + HOUR

    def message(self, records: Records) -> Json:
        """Everything up to now, and nothing after it."""
        known = (self.now - records.start) // STEP
        return {
            "now": self.now,
            "start": self.start,
            "seconds": self.seconds,
            "confidence": CONFIDENCE,
            "step_seconds": STEP,
            "record_start": records.start,
            "usual_watts": records.usual[:known].tolist(),
            "lowest_watts": records.lowest[:known].tolist(),
            "services": [
                {
                    "name": name,
                    "mix": mix,
                    "start": load.start,
                    "requests": load.until(self.now).requests.tolist(),
                    "prompt_tokens": load.until(self.now).prompt_tokens.tolist(),
                    "answer_tokens": load.until(self.now).answer_tokens.tolist(),
                }
                for name, mix, load in records.services
            ],
        }


def questions(records: Records) -> Iterator[Question]:
    first = -(-records.start // HOUR) * HOUR + FIRST * HOUR
    for minutes in MINUTES:
        seconds = 60 * minutes
        for now in range(first, records.end - HOUR - seconds + 1, HOUR):
            yield Question(now, seconds)


@dataclass(frozen=True)
class Answer:
    question: Question
    watts: float | None  # None: nothing can be promised.
    usual: float
    lowest: float  # The lowest level that would have been kept.

    @property
    def kept(self) -> bool:
        return self.watts is None or self.watts >= self.lowest

    @property
    def cut(self) -> float:
        return 0.0 if self.watts is None else max(0.0, self.usual - self.watts)


def judge(records: Records, question: Question, answer: Json) -> Answer:
    watts = answer.get("watts")
    if watts is not None and (
        isinstance(watts, bool) or not isinstance(watts, (int, float)) or not watts > 0
    ):
        raise EntryError(f"watts has to be a number above zero or null, not {watts!r}")
    window = records.window(question.start, question.seconds)
    return Answer(
        question, watts, float(records.usual[window].mean()), float(records.lowest[window].max())
    )


def ask_all(records: Records, start_entry: Callable[[Json], Entry]) -> list[Answer]:
    entry = start_entry({"ebb_bench": VERSION, "contest": "promises"})
    try:
        return [judge(records, q, entry.ask(q.message(records))) for q in questions(records)]
    finally:
        entry.close()


def summary(name: str, answers: Sequence[Answer]) -> Json:
    """The score is the share of the possible cut that was promised, if enough were kept."""
    kept = float(np.mean([a.kept for a in answers]))
    share = sum(a.cut for a in answers) / sum(a.usual - a.lowest for a in answers)
    return {
        "ebb_bench": VERSION,
        "contest": "promises",
        "entry": name,
        "score": round(100 * share, 1) if kept >= CONFIDENCE else 0.0,
        "promises": len(answers),
        "kept_share": round(kept, 4),
        "promised_share": round(share, 4),
    }
