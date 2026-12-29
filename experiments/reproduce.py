"""Runs the experiments again and compares their results with the published ones.

    pip install -e '.[experiments,network]'
    python experiments/reproduce.py --quick          # what is done within a minute
    python experiments/reproduce.py                  # everything, 4.5 hours on four cores
    python experiments/reproduce.py market benchmark-simple

The simulator gives the same bits on every machine, so the files have to be the same to the last
digit. Three things are not here, because they run in real time or on a random number generator that
is not ours: the drills, the live gateway event, and the training of the neural network. The
documents about them say how to run them.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

ROOT = Path(__file__).parents[1]
REPLAY = "data/replays/azure-2024.ebbr"
HELD = "data/twin/deepest-cut.csv"
USUAL = "data/twin/usual-power.csv"
NETWORK = "data/networks/illinois-200.json"
RESULTS = "data/results"


@dataclass(frozen=True)
class Experiment:
    """``{out}`` in the command is the folder for new results. What it prints counts as a file."""

    name: str
    shows: str
    command: list[str]
    files: dict[str, str] = field(default_factory=dict)  # In {out}, and the published one.
    prints: str | None = None  # The published file with what it prints.
    needs: list[str] = field(default_factory=list)  # Published files to put next to the new ones.
    minutes: float = 1  # On one of GitHub's machines with four cores.


def _script(name: str, *arguments: str) -> list[str]:
    return [sys.executable, f"experiments/{name}.py", *arguments]


def _events(name: str, shows: str, minutes: float) -> Experiment:
    """The experiments that play events and write one table."""
    return Experiment(
        name,
        shows,
        _script(f"{name}_events", REPLAY, f"{{out}}/{name}-events.csv"),
        {f"{name}-events.csv": f"{RESULTS}/{name}-events.csv"},
        minutes=minutes,
    )


def _printed(name: str, script: str, shows: str, *arguments: str, minutes: float) -> Experiment:
    printed = f"{RESULTS}/printed/{name}.txt"
    return Experiment(name, shows, _script(script, *arguments), prints=printed, minutes=minutes)


def _bench(contest: str, entry: str, minutes: float) -> Experiment:
    published = ROOT / f"benchmark/results/{contest}/{entry}.json"
    return Experiment(
        f"benchmark-{entry}" if contest == "cuts" else f"benchmark-promises-{entry}",
        f"the benchmark, {contest}: {entry}",
        [
            *(sys.executable, "-m", "ebb.cli", "bench", contest, f"ebb:{entry}"),
            *("--output", f"{{out}}/{contest}-{entry}.json", "--name", "{name}"),
        ],
        {f"{contest}-{entry}.json": str(published.relative_to(ROOT))},
        minutes=minutes,
    )


EXPERIMENTS = [
    _printed("calibration", "calibrate", "how close the simulated server is", minutes=0.1),
    _printed("forecasts", "forecast_errors", "forecasts of traffic", REPLAY, minutes=0.2),
    Experiment(
        "usual-power",
        "five days without any event",
        _script("usual_power", REPLAY, "{out}/usual-power.csv"),
        {"usual-power.csv": USUAL},
        minutes=2.5,
    ),
    Experiment(
        "deepest-cut",
        "the largest cut at any time of the five days",
        _script("deepest_cut", REPLAY, "{out}/deepest-cut.csv"),
        {"deepest-cut.csv": HELD},
        minutes=1.5,
    ),
    _printed("promises", "promises", "promises an hour ahead", REPLAY, HELD, minutes=0.2),
    _printed("first-controller", "first_controller", "the first controller", REPLAY, minutes=3),
    Experiment(
        "grid-events",
        "198 events, each promised an hour ahead",
        _script("grid_events", "run", REPLAY, HELD, "{out}"),
        {name: f"{RESULTS}/{name}" for name in ("grid-events.csv", "grid-events-power.csv")},
        minutes=25,
    ),
    Experiment(
        "settlement",
        "the rules of PJM and of its market monitor",
        _script("settlement", USUAL, "{out}/settlement"),
        {"settlement/settlement.csv": f"{RESULTS}/settlement.csv"},
        needs=[f"{RESULTS}/grid-events.csv", f"{RESULTS}/grid-events-power.csv"],
        prints=f"{RESULTS}/printed/settlement.txt",
        minutes=0.2,
    ),
    _events("training", "training jobs that step back", 11),
    _events("cooling", "cooling that follows the machines", 22),
    _events("battery", "a battery next to the machines", 20),
    _events("planning", "planning the whole event ahead", 23),
    _events("sharing", "sites that answer requests for each other", 17),
    Experiment(
        "pool",
        "one promise for several sites",
        _script("pool_events", REPLAY, HELD, "{out}/pool-promises.csv", "{out}/pool-events.csv"),
        {name: f"{RESULTS}/{name}" for name in ("pool-promises.csv", "pool-events.csv")},
        minutes=7,
    ),
    Experiment(
        "hosting",
        "how large a data center each place of the network can carry",
        _script("hosting_capacity", NETWORK, "{out}/hosting-capacity.csv"),
        {"hosting-capacity.csv": f"{RESULTS}/hosting-capacity.csv"},
        minutes=24,
    ),
    Experiment(
        "overload",
        "every line of the network fails once",
        _script(
            "overload_events",
            NETWORK,
            REPLAY,
            f"{RESULTS}/hosting-capacity.csv",
            "{out}/overload-events.csv",
        ),
        {"overload-events.csv": f"{RESULTS}/overload-events.csv"},
        minutes=22,
    ),
    Experiment(
        "market",
        "six sites bid to supply a cut, and some lie",
        _script(
            "market_events",
            REPLAY,
            *(f"{{out}}/market-{part}.csv" for part in ("offers", "events", "lies")),
        ),
        {
            f"market-{part}.csv": f"{RESULTS}/market-{part}.csv"
            for part in ("offers", "events", "lies")
        },
        minutes=22,
    ),
    Experiment(
        "penalties",
        "what a site promises that only wants to earn",
        _script("penalties", REPLAY, HELD, "{out}/penalties.csv"),
        {"penalties.csv": f"{RESULTS}/penalties.csv"},
        minutes=0.1,
    ),
    *(
        _bench(contest, path.stem, 7 if contest == "cuts" else 0.2)
        for contest in ("promises", "cuts")
        for path in sorted((ROOT / "benchmark/results" / contest).glob("*.json"))
    ),
]


def difference(ours: Path, published: Path) -> str | None:
    """What is different between two files, or None."""
    if not published.exists():
        return "nothing was published"
    if ours.read_bytes() == published.read_bytes():
        return None
    if ours.suffix != ".csv":
        return "not the same"
    with ours.open() as a, published.open() as b:
        rows = list(zip_longest(csv.reader(a), csv.reader(b), fillvalue=[]))
    changed = [i for i, (x, y) in enumerate(rows) if x != y]
    worst = 0.0
    for i in changed:
        for x, y in zip_longest(*rows[i], fillvalue=""):
            try:
                worst = max(worst, abs(float(x) - float(y)) / max(abs(float(y)), 1e-12))
            except ValueError:
                if x != y:
                    return f"{len(changed)} of {len(rows)} lines, first in line {changed[0] + 1}"
    return f"{len(changed)} of {len(rows)} lines, by up to {worst:.2g} of the value"


def run(experiment: Experiment, out: Path) -> list[str]:
    """Runs one, and says what is different."""
    name = experiment.name
    published = [ROOT / path for path in experiment.files.values()]
    if "{name}" in experiment.command and published[0].exists():
        name = json.loads(published[0].read_text())["entry"]
    for path in experiment.needs:
        (out / experiment.name).mkdir(exist_ok=True)
        shutil.copy(ROOT / path, out / experiment.name)
    command = [part.format(out=out, name=name) for part in experiment.command]
    done = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, text=True, env=os.environ)
    if done.returncode != 0:
        return [f"stopped with an error ({done.returncode})"]
    problems = []
    if experiment.prints is not None:
        ours = out / f"{experiment.name}.txt"
        ours.write_text(done.stdout)
        if (what := difference(ours, ROOT / experiment.prints)) is not None:
            problems.append(f"what it prints: {what}")
    for file, path in experiment.files.items():
        if (what := difference(out / file, ROOT / path)) is not None:
            problems.append(f"{file}: {what}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", metavar="name", help="only these experiments")
    parser.add_argument("--quick", action="store_true", help="those of up to a minute")
    parser.add_argument(
        "--list", action="store_true", help="say what there is and how long it takes"
    )
    parser.add_argument("--output", type=Path, default=ROOT / "build/reproduced")
    args = parser.parse_args()
    if unknown := set(args.names) - {e.name for e in EXPERIMENTS}:
        parser.error(f"there is no experiment {', '.join(sorted(unknown))}; try --list")
    chosen = [
        e
        for e in EXPERIMENTS
        if (not args.names or e.name in args.names) and (not args.quick or e.minutes <= 1)
    ]
    if args.list:
        for e in chosen:
            print(f"{e.name:28} {e.minutes:5g} min  {e.shows}")
        return 0
    out: Path = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for i, experiment in enumerate(chosen, 1):
        start = time.monotonic()
        problems = run(experiment, out)
        failed += bool(problems)
        minutes = (time.monotonic() - start) / 60
        verdict = "DIFFERENT" if problems else "the same"
        print(
            f"{i:2}/{len(chosen)} {experiment.name:28} {verdict:10} {minutes:5.1f} min", flush=True
        )
        for problem in problems:
            print(f"      {problem}", flush=True)
    print(f"{len(chosen) - failed} of {len(chosen)} gave the published results.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
