"""Writes the receipts for the tests of the checker: python checker/tests/sample.py checker/tests

The private ones need the library that ``seal/build.sh`` makes. Every proof has fresh random numbers
in it, so those files are different every time.
"""

import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from ebb.ledger import Ledger, Meter, Signer, sign_promise
from ebb.promise import Promise
from ebb.seal import SealingMeter, private_receipt

SITE, METER, GRID = (Signer(bytes([i]) * 32) for i in (1, 2, 3))
START, SECONDS, WATTS = 1_715_600_000, 600, 400_000


def write(path: Path, watts: list[float]) -> None:
    """``watts`` is the power in each reading of the event."""
    promise = Promise(START - 3600, START, SECONDS, WATTS, 500_000, 390_000, 0.95, 40)
    with TemporaryDirectory() as folder, Ledger(Path(folder) / "ledger.jsonl") as ledger:
        meter = Meter(METER, START - 100)
        for _ in range(5):
            ledger.append(meter.read(5_000_000))
        promised = ledger.append(sign_promise(promise, SITE, METER.public))
        for _ in range(3):
            ledger.append(meter.read(5_000_000))
        call = ledger.call(promised, START - 20, GRID)
        for _ in range(2):
            ledger.append(meter.read(5_000_000))
        for power in watts:
            ledger.append(meter.read(10 * power))
        ledger.append(meter.read(5_000_000))
        path.write_text(json.dumps(ledger.receipt(promised, call, SITE), indent=1) + "\n")


def write_private(path: Path, watts: list[float], show_energy: bool) -> None:
    promise = Promise(START - 3600, START, SECONDS, WATTS, 500_000, 390_000, 0.95, 40)
    with TemporaryDirectory() as folder, Ledger(Path(folder) / "ledger.jsonl") as ledger:
        meter = SealingMeter(METER, START - 20, lambda i: hashlib.sha256(bytes([i])).digest())
        promised = ledger.append(sign_promise(promise, SITE, METER.public))
        call = ledger.call(promised, START - 20, GRID)
        openings = []
        for power in [500_000.0] * 2 + watts:
            sealed, opening = meter.read(10 * power)
            ledger.append(sealed)
            openings.append(opening)
        receipt = private_receipt(ledger, promised, call, SITE, openings[2:], show_energy)
        path.write_text(json.dumps(receipt, indent=1) + "\n")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    cut = [480_000.0, 420_000.0] + [390_000.0] * 58
    write(folder / "kept.json", cut)
    write(folder / "late.json", [480_000.0] * 6 + cut[6:])
    write(folder / "broken.json", cut[:20] + [410_000.0] * 30 + cut[50:])
    write_private(folder / "private-kept.json", cut, show_energy=False)
    write_private(folder / "private-energy.json", cut, show_energy=True)
    write_private(folder / "private-broken.json", cut[:20] + [410_000.0] * 30 + cut[50:], True)
