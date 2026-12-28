"""Measure how closely the compact replay file follows the raw Azure traces.

Plays the replay back at its recorded volume over the days that both services cover, and compares it
with the raw records. Run it after ``ebb replay build``::

    python experiments/replay_fidelity.py data/replays/azure-2024.ebbr
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from ebb._engine import Playback, Replay
from ebb.replay import load_azure
from ebb.sources import SOURCES, data_dir


def main(path: Path) -> None:
    replay = Replay.parse(path.read_bytes())
    start, end = replay.common_start, replay.common_end
    seconds = end - start
    played = Playback(replay, start, seed=1).take_until(seconds)
    print(f"{seconds / 86400:.2f} days, {len(played['arrival']):,} requests played back\n")
    print(f"{'':42}{'recorded':>12}{'replayed':>12}")

    for index, service in enumerate(replay.services):
        raw = load_azure(data_dir() / SOURCES[f"azure-{service.name}"].filename, service.name)
        inside = (raw.arrival_us >= start * 1_000_000) & (raw.arrival_us < end * 1_000_000)
        mine = played["service"] == index
        theirs_t = raw.arrival_us[inside] / 1e6 - start
        ours_t = played["arrival"][mine]
        sizes = (
            ("prompt", raw.context_tokens[inside], played["context_tokens"][mine]),
            ("answer", raw.generated_tokens[inside], played["generated_tokens"][mine]),
        )

        def row(label: str, a: float, b: float, name: str = service.name) -> None:
            print(f"{name + ', ' + label:42}{a:12,.1f}{b:12,.1f}")

        row("requests", len(theirs_t), len(ours_t))
        for part, theirs, ours in sizes:
            row(f"mean {part} tokens", theirs.mean(), ours.mean())
            row(f"99th percentile {part} tokens", *(np.percentile(x, 99) for x in (theirs, ours)))
            hourly = [
                np.bincount((t // 3600).astype(int), weights=w)
                for t, w in ((theirs_t, theirs), (ours_t, ours))
            ]
            worst = np.abs(hourly[1] / hourly[0] - 1).max()
            print(f"{service.name + f', largest hourly error in {part} tokens':42}{worst:24.1%}")
        for width in (1, 10, 60):
            counts = [
                np.bincount((t // width).astype(int), minlength=seconds // width)
                for t in (theirs_t, ours_t)
            ]
            row(f"busiest {width} s, requests", counts[0].max(), counts[1].max())
        print()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
