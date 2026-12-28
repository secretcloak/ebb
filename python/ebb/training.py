"""Lets a training job step back for the power grid without losing work.

Any training loop can use it, with two changes::

    from ebb.training import GridFriendly

    grid = GridFriendly("my-model", save, url="http://ebb:8080", key=os.environ["EBB_KEY"])
    for batch in batches:
        train(batch)
        grid.after_step()

``after_step`` returns at once on a normal day. When Ebb needs the power, it calls ``save``, waits
with the model still loaded, and returns when the grid event is over. The job then goes on with the
next step. With ``torch.distributed``, all processes stop after the same step.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

log = logging.getLogger("ebb.training")

ASK_SECONDS = 1.0
# If Ebb falls silent, a job goes on this long after the event should have ended.
SILENCE_SECONDS = 60.0


def write_safely(path: Path, write: Callable[[IO[bytes]], None]) -> None:
    """Replace a file in one go, so that a crash leaves either the old one or the new one."""
    fresh = path.with_name(path.name + ".part")
    with fresh.open("wb") as file:
        write(file)
        file.flush()
        os.fsync(file.fileno())
    fresh.replace(path)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


class _Orders(threading.Thread):
    """Tells Ebb once a second how the job is doing, and remembers what it answers."""

    def __init__(self, url: str, key: str | None, report: Callable[[], dict[str, Any]]) -> None:
        super().__init__(name="ebb", daemon=True)
        self._request = {"Content-Type": "application/json"}
        if key:
            self._request["Authorization"] = f"Bearer {key}"
        self._url = url
        self._report = report
        self._pause_until = 0.0
        self._works = True
        self._closed = threading.Event()
        self._news = threading.Event()

    @property
    def pause(self) -> bool:
        return time.monotonic() < self._pause_until and not self._closed.is_set()

    def ask(self) -> None:
        body = json.dumps(self._report()).encode()
        request = urllib.request.Request(self._url, body, self._request, method="POST")
        with urllib.request.urlopen(request, timeout=5) as reply:
            order = json.loads(reply.read())
        now = time.monotonic()
        self._pause_until = now + order["seconds_left"] + SILENCE_SECONDS if order["pause"] else now

    def run(self) -> None:
        while not self._closed.is_set():
            error: Exception | None = None
            try:
                self.ask()
            except (OSError, ValueError, KeyError, TypeError) as found:
                error = found
            if (error is None) != self._works:
                self._works = error is None
                log.warning("Ebb %s", "answers again" if error is None else f"is silent: {error}")
            self._news.wait(ASK_SECONDS)
            self._news.clear()

    def tell_now(self) -> None:
        self._news.set()

    def close(self) -> None:
        self._closed.set()
        self._news.set()


def _all_processes(first_says: bool) -> bool:
    """What the first process of a distributed job says. Others wait for it here."""
    torch = sys.modules.get("torch")
    if torch is None or not torch.distributed.is_available():
        return first_says
    group = torch.distributed
    if not group.is_initialized() or group.get_world_size() == 1:
        return first_says
    device = "cuda" if group.get_backend() == "nccl" else "cpu"
    word = torch.tensor([int(first_says)], device=device)
    group.broadcast(word, src=0)
    return bool(word.item())


class GridFriendly:
    """The link between one training job and Ebb."""

    def __init__(
        self,
        name: str,
        save: Callable[[], None],
        *,
        url: str,
        key: str | None = None,
        steps: int = 0,
        agree: Callable[[bool], bool] = _all_processes,
    ) -> None:
        """``steps`` is how many steps the checkpoint had from which the job starts.

        In a distributed job, every process creates one of these. Only the first one talks to Ebb.
        """
        self.steps = steps
        self.saved_steps = steps
        self.state = "training"
        self._save = save
        self._agree = agree
        self._orders: _Orders | None = None
        if int(os.environ.get("RANK", "0")) == 0:
            address = f"{url.rstrip('/')}/ebb/training/{name}"
            self._orders = _Orders(address, key, self._report)
            self._orders.start()

    def _report(self) -> dict[str, Any]:
        return {"state": self.state, "steps": self.steps, "saved_steps": self.saved_steps}

    def _should_pause(self) -> bool:
        return self._agree(self._orders is not None and self._orders.pause)

    def _enter(self, state: str) -> None:
        self.state = state
        if self._orders is not None:
            self._orders.tell_now()

    def saved(self) -> None:
        """Tell Ebb about a checkpoint of the job's own accord, saved after `after_step`."""
        self.saved_steps = self.steps

    def after_step(self) -> None:
        """Call this after every step, in every process of the job."""
        self.steps += 1
        if not self._should_pause():
            return
        log.info("the grid needs power: saving after step %d", self.steps)
        self._enter("saving")
        self._save()
        self.saved()
        self._enter("paused")
        while self._should_pause():
            time.sleep(0.2)
        log.info("going on with step %d", self.steps + 1)
        self._enter("training")

    def close(self) -> None:
        """Say goodbye to Ebb. A job that waits goes on."""
        if self._orders is not None:
            self._orders.close()
