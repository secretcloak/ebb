from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from ebb.ledger import Ledger, Signer, sign_promise
from ebb.promise import Promise
from ebb.seal import Opening, SealingMeter, available, private_receipt, seal

pytestmark = pytest.mark.skipif(not available(), reason="seal/build.sh has not been run")
SITE, METER, GRID = (Signer(bytes([i]) * 32) for i in (1, 2, 3))
START, SECONDS, WATTS = 1_715_600_000, 600, 400_000
CHECKER = Path(__file__).parents[1] / "checker/cli.js"


def receipt(folder: Path, watts: list[float], show_energy: bool = False) -> dict[str, object]:
    promise = Promise(START - 3600, START, SECONDS, WATTS, 500_000, 390_000, 0.95, 40)
    with Ledger(folder / "ledger.jsonl") as ledger:
        promised = ledger.append(sign_promise(promise, SITE, METER.public))
        call = ledger.call(promised, START - 20, GRID)
        meter = SealingMeter(METER, START)
        openings = []
        for power in watts:
            sealed, opening = meter.read(10 * power)
            assert sealed.signed_by(METER.public)
            ledger.append(sealed)
            openings.append(opening)
        return private_receipt(ledger, promised, call, SITE, openings, show_energy)


def test_equal_readings_have_different_seals() -> None:
    one, other = (Opening(5, hashlib.sha256(bytes([i])).digest()) for i in range(2))
    assert seal(one) != seal(other)
    assert seal(one) == seal(Opening(5, one.secret))


def test_there_is_a_proof_exactly_if_the_promise_was_kept(tmp_path: Path) -> None:
    def proved(name: str, watts: list[float]) -> bool:
        (tmp_path / name).mkdir()
        return "proof" in receipt(tmp_path / name, watts)

    at_the_limit = [450_000.0] * 5 + [float(WATTS)] * 55
    assert proved("kept", at_the_limit)
    assert not proved("a joule too much", [*at_the_limit[:-1], WATTS + 0.1])
    assert not proved("late", [450_000.0] * 6 + [380_000.0] * 54)


def test_the_receipt_does_not_show_the_readings(tmp_path: Path) -> None:
    made = json.dumps(receipt(tmp_path, [391_234.5] * 60))
    assert "joules" not in made
    assert "3912345" not in made


@pytest.mark.skipif(shutil.which("node") is None, reason="the checker needs Node")
def test_the_checker_accepts_it(tmp_path: Path) -> None:
    file = tmp_path / "receipt.json"
    file.write_text(json.dumps(receipt(tmp_path, [390_000.0] * 60, show_energy=True)))
    done = subprocess.run(
        ["node", CHECKER, file, "--grid-key", GRID.public], capture_output=True, text=True
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "390.0 kW on average" in done.stdout
    assert "KEPT, and proved without showing a reading" in done.stdout


def test_every_reading_of_the_event_needs_its_opening(tmp_path: Path) -> None:
    with Ledger(tmp_path / "ledger.jsonl") as ledger:
        promise = Promise(START - 3600, START, SECONDS, WATTS, 500_000, 390_000, 0.95, 40)
        promised = ledger.append(sign_promise(promise, SITE, METER.public))
        call = ledger.call(promised, START - 20, GRID)
        with pytest.raises(ValueError, match="one opening for each reading"):
            private_receipt(ledger, promised, call, SITE, [])
