"""Builds the paper, docs/paper/ebb.pdf, from its text and the published results.

pip install typst==0.15.2
python docs/paper/build.py
"""

from __future__ import annotations

from pathlib import Path

import typst

HERE = Path(__file__).parent


def main() -> None:
    # Only the fonts that come with Typst, so that every machine builds the same pages.
    typst.compile(
        HERE / "ebb.typ", output=HERE / "ebb.pdf", root=HERE.parents[1], ignore_system_fonts=True
    )


if __name__ == "__main__":
    main()
