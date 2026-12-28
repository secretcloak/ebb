"""The evidence behind a promise: signed statements in a ledger that can only grow.

Three parties sign. The site signs what it promises, the grid operator signs when it calls on a
promise, and the meter signs every reading. Each statement is a few lines of text, so what is signed
is exactly what a person reads. The ledger is a Merkle tree over the statements, built as in RFC
6962. Its root changes if any earlier statement is changed, removed or moved, and the operator's
call names the root that it saw.

``Ledger.receipt`` cuts out everything from the promise to the end of the event. The program in
``checker`` needs only that and the operator's public key. It shares no code with this file.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from ebb.promise import Promise

READING_SECONDS = 10


class Signer:
    """A private key of the site, the meter or the grid operator."""

    def __init__(self, seed: bytes | None = None) -> None:
        """Pass a ``seed`` of 32 bytes only to load a key, or to repeat a simulation."""
        self._key = (
            Ed25519PrivateKey.generate()
            if seed is None
            else Ed25519PrivateKey.from_private_bytes(seed)
        )
        self.public = self._key.public_key().public_bytes_raw().hex()

    def sign(self, kind: str, **fields: int | str) -> Statement:
        text = "\n".join([f"ebb {kind} 1", *(f"{key} {value}" for key, value in fields.items())])
        return Statement(text, self._key.sign(text.encode()).hex())


@dataclass(frozen=True)
class Statement:
    """Lines of text and the Ed25519 signature over them."""

    text: str
    signature: str

    @property
    def kind(self) -> str:
        return self.text.split(" ", 2)[1]

    @property
    def fields(self) -> dict[str, str]:
        return dict(line.split(" ", 1) for line in self.text.split("\n")[1:])

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()

    def signed_by(self, public: str) -> bool:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public))
        try:
            key.verify(bytes.fromhex(self.signature), self.text.encode())
        except InvalidSignature:
            return False
        return True


def sign_promise(promise: Promise, site: Signer, meter: str) -> Statement:
    """The promise names the keys of the site and of the meter that will measure it."""
    return site.sign(
        "promise",
        site=site.public,
        meter=meter,
        made=promise.made_at,
        start=promise.start,
        seconds=promise.seconds,
        watts=int(promise.watts),
        usual=round(promise.usual_watts),
    )


class Meter:
    """Signs the energy of each ten seconds, with a number that goes up by one."""

    def __init__(self, signer: Signer, start: int) -> None:
        self._signer = signer
        self._start = start
        self._number = 0

    def read(self, joules: float) -> Statement:
        reading = self._signer.sign(
            "reading",
            number=self._number,
            start=self._start,
            seconds=READING_SECONDS,
            joules=round(joules),
        )
        self._number += 1
        self._start += READING_SECONDS
        return reading


class Tree:
    """The root of a growing Merkle tree, from the roots of its complete parts, largest first."""

    def __init__(self, size: int = 0, parts: Iterable[bytes] = ()) -> None:
        self.size = size
        self.parts = list(parts)

    def append(self, leaf: bytes) -> None:
        node = hashlib.sha256(b"\0" + leaf).digest()
        size = self.size
        while size & 1:
            node = hashlib.sha256(b"\1" + self.parts.pop() + node).digest()
            size >>= 1
        self.parts.append(node)
        self.size += 1

    @property
    def root(self) -> str:
        if not self.parts:
            return hashlib.sha256().hexdigest()
        node = self.parts[-1]
        for part in reversed(self.parts[:-1]):
            node = hashlib.sha256(b"\1" + part + node).digest()
        return node.hex()


class Ledger:
    """Statements in the order in which they were made, kept in a file that is only added to."""

    def __init__(self, path: Path) -> None:
        """Opens or creates the file. A last line cut short by a crash is dropped."""
        self._entries: list[Statement] = []
        self._tree = Tree()
        self._before: list[list[bytes]] = []  # The parts of the tree before each entry.
        self._file: BinaryIO = path.open("a+b")
        self._file.seek(0)
        complete = 0
        for line in self._file:
            if not line.endswith(b"\n"):
                self._file.truncate(complete)
                break
            complete += len(line)
            self._add(Statement(**json.loads(line)))

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[Statement]:
        return iter(self._entries)

    def __getitem__(self, index: int) -> Statement:
        return self._entries[index]

    def close(self) -> None:
        self._file.close()

    @property
    def root(self) -> str:
        return self._tree.root

    def append(self, statement: Statement) -> int:
        """Returns the statement's place once it is safely on disk."""
        line = json.dumps({"text": statement.text, "signature": statement.signature})
        self._file.write(line.encode() + b"\n")
        self._file.flush()
        os.fsync(self._file.fileno())
        self._add(statement)
        return len(self._entries) - 1

    def _add(self, statement: Statement) -> None:
        self._before.append(list(self._tree.parts))
        self._tree.append(leaf(statement))
        self._entries.append(statement)

    def call(self, promise: int, at: int, grid: Signer) -> int:
        """The grid operator calls on a promise and signs the state of the ledger that it saw."""
        return self.append(
            grid.sign(
                "call",
                promise=self._entries[promise].hash,
                at=at,
                size=len(self),
                root=self.root,
            )
        )

    def receipt(self, promise: int, call: int, site: Signer) -> dict[str, object]:
        """Everything from the promise until now, with what is needed to recompute the root."""
        if not 0 <= promise < call < len(self):
            raise ValueError("the promise must come before the call, and both be in the ledger")
        end = site.sign("checkpoint", size=len(self), root=self.root)
        return {
            "format": "ebb receipt 1",
            "first": promise,
            "before": [part.hex() for part in self._before[promise]],
            "call": call,
            "entries": [[s.text, s.signature] for s in self._entries[promise:]],
            "checkpoint": [end.text, end.signature],
        }


def leaf(statement: Statement) -> bytes:
    """What the tree holds for a statement: its text and its signature."""
    return f"{statement.text}\n{statement.signature}".encode()
