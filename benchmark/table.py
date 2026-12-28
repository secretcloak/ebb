"""Writes the tables of results into docs/benchmark.md, from the files in benchmark/results.

python benchmark/table.py
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
PAGE = HERE.parent / "docs/benchmark.md"


def cuts(results: list[dict[str, Any]]) -> Iterator[str]:
    yield "| Controller | Score | Limits kept | Urgent requests | Rebound | Work postponed |"
    yield "| --- | ---: | ---: | ---: | ---: | ---: |"
    for r in results:
        yield (
            f"| {r['entry']} | {r['score']:.1f} | {r['kept']} of {r['events']} "
            f"| {r['worst_urgent_slowdown']:.2f} x | {r['worst_rebound']:.2f} x "
            f"| {r['postponed_gpu_hours']:,.0f} GPU-hours |"
        )


def promises(results: list[dict[str, Any]]) -> Iterator[str]:
    yield "| Forecaster | Score | Promises kept | Promised, of what was possible |"
    yield "| --- | ---: | ---: | ---: |"
    for r in results:
        yield (
            f"| {r['entry']} | {r['score']:.1f} | {r['kept_share']:.1%} "
            f"| {r['promised_share']:.1%} |"
        )


def fill(page: str) -> str:
    """The page with new tables."""
    for contest, table in (("cuts", cuts), ("promises", promises)):
        files = sorted((HERE / "results" / contest).glob("*.json"))
        results = [json.loads(path.read_text()) for path in files]
        results.sort(key=lambda r: (-r["score"], -r.get("kept", r.get("kept_share", 0))))
        start, end = f"<!-- {contest} -->\n", f"<!-- end of {contest} -->"
        before, rest = page.split(start)
        page = before + start + "\n".join(table(results)) + "\n" + end + rest.split(end)[1]
    return page


if __name__ == "__main__":
    PAGE.write_text(fill(PAGE.read_text()))
