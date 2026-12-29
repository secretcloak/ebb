"""Writes the tables of results into the pages, from the files in benchmark/results.

python benchmark/table.py
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from statistics import mean
from typing import Any

HERE = Path(__file__).parent
DOCS = HERE.parent / "docs"
PAGES = {DOCS / "benchmark.md": ("cuts", "promises"), DOCS / "rivals.md": ("sites",)}

Results = list[dict[str, Any]]


def load(contest: str) -> Results:
    """All entries of a contest, the best one first."""
    files = sorted((HERE / "results" / contest).glob("*.json"))
    results = [json.loads(path.read_text()) for path in files]
    return sorted(results, key=lambda r: (-r["score"], -r.get("kept", r.get("kept_share", 0))))


def cuts(results: Results) -> Iterator[str]:
    yield "| Controller | Score | Limits kept | Urgent requests | Rebound | Work postponed |"
    yield "| --- | ---: | ---: | ---: | ---: | ---: |"
    for r in results:
        yield (
            f"| {r['entry']} | {r['score']:.1f} | {r['kept']} of {r['events']} "
            f"| {r['worst_urgent_slowdown']:.2f} x | {r['worst_rebound']:.2f} x "
            f"| {int(r['postponed_gpu_hours'] + 0.5):,} GPU-hours |"
        )


def promises(results: Results) -> Iterator[str]:
    yield "| Forecaster | Score | Promises kept | Promised, of what was possible |"
    yield "| --- | ---: | ---: | ---: |"
    for r in results:
        yield (
            f"| {r['entry']} | {r['score']:.1f} | {r['kept_share']:.1%} "
            f"| {r['promised_share']:.1%} |"
        )


def by_kind(result: dict[str, Any]) -> dict[str, float]:
    """The average score for each site and cut, and for the events with a surprise."""
    scores: dict[str, list[float]] = {}
    for event in result["each"]:
        site, cut, _, *surprise = event["event"].split(", ")
        scores.setdefault("surprises" if surprise else f"{site}, {cut}", []).append(event["score"])
    return {kind: mean(each) for kind, each in scores.items()}


def sites(results: Results) -> Iterator[str]:
    kinds = list(by_kind(results[0]))
    yield "| | " + " | ".join(kind.replace(", ", "<br>") for kind in kinds) + " |"
    yield "| --- |" + " ---: |" * len(kinds)
    best = {kind: max(by_kind(r)[kind] for r in results) for kind in kinds}
    for r in results:
        cells = []
        for kind, score in by_kind(r).items():
            cells.append(f"**{score:.0f}**" if score > best[kind] - 0.05 else f"{score:.0f}")
        yield f"| {r['entry']} | " + " | ".join(cells) + " |"


TABLES: dict[str, tuple[str, Callable[[Results], Iterator[str]]]] = {
    "cuts": ("cuts", cuts),
    "promises": ("promises", promises),
    "sites": ("cuts", sites),
}


def fill(page: str, tables: tuple[str, ...]) -> str:
    """The page with new tables."""
    for name in tables:
        contest, table = TABLES[name]
        start, end = f"<!-- {name} -->\n", f"<!-- end of {name} -->"
        before, rest = page.split(start)
        page = before + start + "\n".join(table(load(contest))) + "\n" + end + rest.split(end)[1]
    return page


if __name__ == "__main__":
    for path, tables in PAGES.items():
        path.write_text(fill(path.read_text(), tables))
