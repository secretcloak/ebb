"""Cuts two pieces of recorded traffic, thinned out to what one GPU can serve.

    python experiments/gpu/workload.py data/replays/azure-2024.ebbr experiments/gpu/workload.json.gz

``busy`` is a quarter of an hour of a weekday morning, when traffic climbs. ``quiet`` is five
minutes of the night. Each request is its time in seconds, prompt tokens, answer tokens and service.
"""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

from ebb._engine import Playback, Replay

# Name, Unix time, seconds, requests a second.
PIECES = (
    ("busy", 1_715_695_200, 900, 1.5),  # 14 May 2024, 14:00 UTC.
    ("quiet", 1_715_655_600, 300, 0.4),  # 14 May 2024, 03:00 UTC.
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    pieces = {}
    for name, start, seconds, rate in PIECES:
        recorded = len(Playback(replay, start).take_until(seconds)["arrival"]) / seconds
        played = Playback(replay, start, rate / recorded).take_until(seconds)
        columns = (played[k] for k in ("arrival", "context_tokens", "generated_tokens", "service"))
        pieces[name] = [
            [round(float(at), 3), int(prompt), int(answer), int(service)]
            for at, prompt, answer, service in zip(*columns, strict=True)
        ]
        tokens = [sum(r[i] for r in pieces[name]) / seconds for i in (1, 2)]
        print(
            f"{name}: {len(pieces[name])} requests, {tokens[0]:.0f} prompt and "
            f"{tokens[1]:.0f} answer tokens a second"
        )
    args.output.write_bytes(gzip.compress(json.dumps(pieces).encode(), 9, mtime=0))


if __name__ == "__main__":
    main()
