"""Runs promised grid events, records them in ledgers and writes a receipt for each.

    python experiments/receipts.py data/replays/azure-2024.ebbr data/results/grid-events.csv \\
        build/receipts --events 8
    node experiments/tamper.js build/receipts/*.json   # tries to cheat with every reading

The events are spread evenly over the 30-minute events in ``grid-events.csv``. The keys are test
keys: a real meter makes its own and never lets it out.

With ``--private`` each event also gets a private receipt, which shows no reading, and a lie. The
lie is about the same readings and a lower promise that they break. The site pretends to the prover
that each reading was at that level.
"""

from __future__ import annotations

import argparse
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import numpy.typing as npt
from ebb._engine import Replay
from ebb.events import run_event
from ebb.ledger import READING_SECONDS, Ledger, Meter, Signer, sign_promise
from ebb.promise import HOUR, Promise
from ebb.seal import Opening, SealingMeter, private_receipt

SITE, METER, GRID = (Signer(bytes([i]) * 32) for i in (1, 2, 3))
NOTICE = 600  # Seconds between the operator's call and the event.


def receipt(promise: Promise, energy: npt.NDArray[np.float64]) -> dict[str, object]:
    with TemporaryDirectory() as folder, Ledger(Path(folder) / "ledger.jsonl") as ledger:
        promised = ledger.append(sign_promise(promise, SITE, METER.public))
        call = ledger.call(promised, promise.start - NOTICE, GRID)
        meter = Meter(METER, promise.start)
        for joules in energy:
            ledger.append(meter.read(joules))
        return ledger.receipt(promised, call, SITE)


def private(promise: Promise, energy: npt.NDArray[np.float64], lie: bool) -> dict[str, object]:
    with TemporaryDirectory() as folder, Ledger(Path(folder) / "ledger.jsonl") as ledger:
        promised = ledger.append(sign_promise(promise, SITE, METER.public))
        call = ledger.call(promised, promise.start - NOTICE, GRID)
        meter = SealingMeter(METER, promise.start)
        openings = []
        for joules in energy:
            sealed, opening = meter.read(joules)
            ledger.append(sealed)
            most = promise.watts * READING_SECONDS
            openings.append(Opening(min(opening.joules, most), opening.secret) if lie else opening)
        during = openings[: promise.seconds // READING_SECONDS]
        return private_receipt(ledger, promised, call, SITE, during, show_energy=not lie)


def receipts(replay: Replay, row: dict[str, str], hide: bool) -> dict[str, dict[str, object]]:
    start, minutes, watts = int(row["start"]), int(row["minutes"]), int(row["promised"])
    promise = Promise(start - HOUR, start, 60 * minutes, watts, float(row["usual"]), watts, 0.95, 0)
    power = run_event(replay, start, None, minutes, 10, watts=promise.watts).power
    energy = power.reshape(-1, READING_SECONDS).sum(axis=1)
    made = {f"{start}.json": receipt(promise, energy)}
    if hide:
        lower = replace(promise, watts=int(0.9 * power[: promise.seconds].mean()))
        made[f"{start}.private.json"] = private(promise, energy, lie=False)
        made[f"{start}.lie.json"] = private(lower, energy, lie=True)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("events_file", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--events", type=int, default=8)
    parser.add_argument("--private", action="store_true", help="needs seal/build.sh")
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    with args.events_file.open() as file:
        rows = [row for row in csv.DictReader(file) if row["minutes"] == "30"]
    chosen = [rows[i] for i in np.linspace(0, len(rows) - 1, args.events).round().astype(int)]
    args.folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor() as pool:
        for made in pool.map(lambda row: receipts(replay, row, args.private), chosen):
            for name, content in made.items():
                (args.folder / name).write_text(json.dumps(content, indent=1) + "\n")
                print(args.folder / name)


if __name__ == "__main__":
    main()
