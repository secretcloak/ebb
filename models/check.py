"""Try every order of events in the models, and show that no rule can be left out.

    python models/check.py tla2tools.jar            # about two minutes
    python models/check.py tla2tools.jar --more     # bigger cases instead, up to an hour

The jar is TLC, the model checker of TLA+: https://github.com/tlaplus/tlaplus/releases
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).parent

# The numbers count steps of time. One step is a second, if the lease lasts three.
STEERING: dict[str, object] = {
    "Copies": 2,
    "Wait": 3,
    "Trust": 2,
    "MaxTerm": 3,
    "AskFirst": True,
    "Patient": True,
    "Wary": True,
    "Punctual": True,
    "CutOff": False,
}
SLEEPING: dict[str, object] = {
    "Copies": 2,
    "MaxVersion": 3,
    "MaxTerm": 2,
    "Acknowledge": True,
    "Informed": True,
}
STEERS = "OnlyOneSteers EachTakeoverHasItsNumber"
SLEEPS = "NobodyIsCutOff"

# The model, its rules, and whether they should hold.
CASES: list[tuple[str, str, dict[str, object], bool]] = [
    ("only one copy steers", "Steering", {}, True),
    ("... if the leader trusts its right longer than others wait", "Steering", {"Trust": 4}, False),
    ("... without asking the others first", "Steering", {"AskFirst": False}, False),
    ("... without waiting for one that is silent", "Steering", {"Patient": False}, False),
    ("... if a frozen copy just goes on", "Steering", {"Wary": False}, False),
    ("... if a late answer counts", "Steering", {"Punctual": False}, False),
    ("... if working copies cannot reach each other", "Steering", {"CutOff": True}, False),
    ("no server is put to sleep under a request", "Sleeping", {}, True),
    ("... without asking the other copies", "Sleeping", {"Acknowledge": False}, False),
    ("... if new copies start at once", "Sleeping", {"Informed": False}, False),
]
MORE: list[tuple[str, str, dict[str, object], bool]] = [
    ("only one copy steers, four takeovers", "Steering", {"MaxTerm": 4}, True),
    ("only one copy steers, finer steps", "Steering", {"Wait": 5, "Trust": 4, "MaxTerm": 2}, True),
    ("no server is put to sleep, three copies", "Sleeping", {"Copies": 3, "MaxTerm": 1}, True),
    ("only one of three copies steers", "Steering", {"Copies": 3, "MaxTerm": 2}, True),
]


def configuration(constants: dict[str, object], invariants: str) -> str:
    names = [f"copy{number}" for number in range(1, int(str(constants["Copies"])) + 1)]
    values = {**constants, "Copies": f"{{{', '.join(names)}}}", "Nobody": "Nobody"}
    lines = ["SPECIFICATION Spec", "SYMMETRY Symmetry", "CHECK_DEADLOCK FALSE"]
    lines += [f"INVARIANTS {invariants}", "CONSTANTS", *(f"  {name} = {name}" for name in names)]
    lines += [
        f"  {name} = {str(value).upper() if value is True or value is False else value}"
        for name, value in values.items()
    ]
    return "\n".join(lines) + "\n"


def check(jar: Path, model: str, changes: dict[str, object], memory: str) -> tuple[bool, str]:
    """Whether the invariants hold, and what TLC says about it."""
    constants, invariants = (STEERING, STEERS) if model == "Steering" else (SLEEPING, SLEEPS)
    with tempfile.TemporaryDirectory() as folder:
        shutil.copy(HERE / f"{model}.tla", folder)
        config = Path(folder) / f"{model}.cfg"
        config.write_text(configuration({**constants, **changes}, invariants))
        command = ["java", f"-Xmx{memory}", "-XX:+UseParallelGC", "-cp", str(jar), "tlc2.TLC"]
        options = ["-workers", "auto", "-config", config.name]
        done = subprocess.run(
            [*command, *options, f"{model}.tla"],
            cwd=folder,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    if "No error has been found" in done.stdout:
        return True, done.stdout
    if re.search(r"Invariant \w+ is violated", done.stdout):
        return False, done.stdout
    raise RuntimeError(done.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jar", type=Path)
    parser.add_argument("--more", action="store_true", help="only the bigger cases")
    parser.add_argument("--memory", default="6g")
    args = parser.parse_args()
    surprises = 0
    for name, model, changes, expected in MORE if args.more else CASES:
        begins = time.monotonic()
        holds, said = check(args.jar.resolve(), model, changes, args.memory)
        (states,) = re.findall(r"([\d,]+) distinct states found", said)[-1:]
        steps = len(re.findall(r"^State \d+:", said, re.M))
        found = f"holds in all {states} states" if holds else f"broken in {steps - 1} steps"
        print(f"{name}: {found} ({time.monotonic() - begins:.0f} s)", flush=True)
        if holds is not expected:
            surprises += 1
            print(said if not holds else "  This rule was expected to be needed.")
    return 1 if surprises else 0


if __name__ == "__main__":
    sys.exit(main())
