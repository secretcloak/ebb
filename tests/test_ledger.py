from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from ebb.ledger import Ledger, Meter, Signer, Statement, Tree, sign_promise
from ebb.promise import Promise

SITE, METER, GRID = (Signer(bytes([i]) * 32) for i in (1, 2, 3))
PROMISE = Promise(
    made_at=1_000_000,
    start=1_003_600,
    seconds=1800,
    watts=400_000.7,
    usual_watts=500_000.0,
    forecast_watts=380_000.0,
    confidence=0.95,
    past_windows=40,
)


def slow_root(leaves: list[bytes]) -> bytes:
    """The definition in RFC 6962, section 2.1."""
    if not leaves:
        return hashlib.sha256().digest()
    if len(leaves) == 1:
        return hashlib.sha256(b"\0" + leaves[0]).digest()
    split = 1
    while split * 2 < len(leaves):
        split *= 2
    return hashlib.sha256(b"\1" + slow_root(leaves[:split]) + slow_root(leaves[split:])).digest()


def test_the_tree_matches_the_definition_at_every_size() -> None:
    leaves = [bytes([i]) * i for i in range(70)]
    tree = Tree()
    for size, new in enumerate(leaves):
        assert tree.root == slow_root(leaves[:size]).hex()
        tree.append(new)


def test_a_statement_is_readable_and_its_signature_covers_all_of_it() -> None:
    promise = sign_promise(PROMISE, SITE, METER.public)
    assert promise.text.split("\n") == [
        "ebb promise 1",
        f"site {SITE.public}",
        f"meter {METER.public}",
        "made 1000000",
        "start 1003600",
        "seconds 1800",
        "watts 400000",  # Rounded down: never a better promise than the engine made.
        "usual 500000",
    ]
    assert promise.signed_by(SITE.public)
    assert not promise.signed_by(METER.public)
    changed = Statement(promise.text.replace("400000", "400001"), promise.signature)
    assert not changed.signed_by(SITE.public)


def test_the_meter_leaves_no_gaps() -> None:
    meter = Meter(METER, 1_003_600)
    readings = [meter.read(4_000_000.4).fields for _ in range(3)]
    assert [r["number"] for r in readings] == ["0", "1", "2"]
    assert [r["start"] for r in readings] == ["1003600", "1003610", "1003620"]
    assert readings[0]["joules"] == "4000000"


def test_the_ledger_survives_a_restart_and_a_torn_last_line(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    meter = Meter(METER, 0)
    with Ledger(path) as ledger:
        for i in range(5):
            assert ledger.append(meter.read(i)) == i
        root, entries = ledger.root, list(ledger)
    with path.open("ab") as file:
        file.write(b'{"text": "ebb read')
    with Ledger(path) as ledger:
        assert (ledger.root, list(ledger)) == (root, entries)
        ledger.append(meter.read(5))
    with Ledger(path) as ledger:
        assert len(ledger) == 6
        assert [s.fields["number"] for s in ledger] == [str(i) for i in range(6)]


def test_a_receipt_holds_everything_since_the_promise(tmp_path: Path) -> None:
    with Ledger(tmp_path / "ledger.jsonl") as ledger:
        meter = Meter(METER, PROMISE.start - 30)
        for _ in range(3):
            ledger.append(meter.read(5_000_000))
        promise = ledger.append(sign_promise(PROMISE, SITE, METER.public))
        with pytest.raises(ValueError, match="before the call"):
            ledger.receipt(promise, promise, SITE)
        seen = ledger.root
        call = ledger.call(promise, PROMISE.start - 5, GRID)
        ledger.append(meter.read(4_000_000))
        receipt = json.loads(json.dumps(ledger.receipt(promise, call, SITE)))
    assert ledger[call].fields["root"] == seen
    assert ledger[call].fields["promise"] == ledger[promise].hash
    assert (receipt["first"], receipt["call"], len(receipt["entries"])) == (3, 4, 3)
    assert len(receipt["before"]) == 2  # Three entries: a pair and a single one.
