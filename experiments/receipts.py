"""Runs promised grid events, records them in ledgers and writes a receipt for each.

    python experiments/receipts.py data/replays/azure-2024.ebbr data/results/grid-events.csv \\
        build/receipts --events 8
    node experiments/tamper.js build/receipts/*.json   # tries to cheat with every reading

The events are spread evenly over the 30-minute events in ``grid-events.csv``. The keys are test
keys: a real meter makes its own and never lets it out.
"""

from __future__ import annotations

import argparse
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from ebb._engine import Replay
from ebb.events import run_event
from ebb.ledger import READING_SECONDS, Ledger, Meter, Signer, sign_promise
from ebb.promise import HOUR, Promise

SITE, METER, GRID = (Signer(bytes([i]) * 32) for i in (1, 2, 3))
NOTICE = 600  # Seconds between the operator's call and the event.


def receipt(replay: Replay, row: dict[str, str]) -> dict[str, object]:
    start, minutes, watts = int(row["start"]), int(row["minutes"]), int(row["promised"])
    promise = Promise(start - HOUR, start, 60 * minutes, watts, float(row["usual"]), watts, 0.95, 0)
    power = run_event(replay, start, None, minutes, 10, watts=promise.watts).power
    with TemporaryDirectory() as folder, Ledger(Path(folder) / "ledger.jsonl") as ledger:
        promised = ledger.append(sign_promise(promise, SITE, METER.public))
        call = ledger.call(promised, start - NOTICE, GRID)
        meter = Meter(METER, start)
        for joules in power.reshape(-1, READING_SECONDS).sum(axis=1):
            ledger.append(meter.read(joules))
        return ledger.receipt(promised, call, SITE)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("events_file", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--events", type=int, default=8)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    with args.events_file.open() as file:
        rows = [row for row in csv.DictReader(file) if row["minutes"] == "30"]
    chosen = [rows[i] for i in np.linspace(0, len(rows) - 1, args.events).round().astype(int)]
    args.folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor() as pool:
        for row, made in zip(chosen, pool.map(lambda r: receipt(replay, r), chosen), strict=True):
            path = args.folder / f"{row['start']}.json"
            path.write_text(json.dumps(made, indent=1) + "\n")
            print(path)


if __name__ == "__main__":
    main()
