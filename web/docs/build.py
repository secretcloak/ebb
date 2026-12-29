"""Builds the documentation site from docs/*.md.

    pip install -r web/docs/requirements.txt
    python web/docs/build.py build/web/site        # writes build/web/site/docs

The pages on GitHub and on the site are the same files. Links between pages become links on the
site, and links to the code go to GitHub.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from string import Template
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
DOCS = ROOT / "docs"
CODE = "https://github.com/secretcloak/ebb/blob/main/"

# Every page of docs/ has to be here, in the order in which one would read them.
SECTIONS: dict[str, dict[str, str]] = {
    "Start": {
        "start": "Run it on your computer",
        "results": "The whole story",
        "assumptions": "What is measured, what is assumed",
    },
    "Promise": {
        "forecasting": "Forecasting traffic",
        "promises": "Deciding what to promise",
        "events": "198 grid events",
    },
    "Keep": {
        "first-controller": "The first controller",
        "training": "Training jobs",
        "cooling": "Cooling and losses",
        "battery": "A battery",
        "planning": "Planning ahead",
        "learning": "A controller that learned",
    },
    "Prove": {
        "evidence": "Receipts",
        "settlement": "How the grid would score it",
    },
    "Run it for real": {
        "gateway": "The gateway",
        "kubernetes": "Kubernetes",
        "copies": "Several copies",
        "openadr": "The grid operator's link",
        "drills": "Failure drills",
    },
    "Beyond one site": {
        "sharing": "Sharing work",
        "pooling": "One promise for many",
        "network": "A power network",
        "hosting": "What it is worth to the grid",
        "market": "A market for cuts",
    },
    "Compare": {
        "benchmark": "The benchmark",
        "rivals": "Published rivals",
    },
}


@dataclass
class Page:
    name: str
    short: str
    section: str
    title: str = ""
    body: str = ""
    first: str = ""  # The first paragraph, as plain text.
    anchors: set[str] = field(default_factory=set)
    links: list[tuple[str, str]] = field(default_factory=list)  # Page and anchor.
    search: list[dict[str, str]] = field(default_factory=list)
    images: set[str] = field(default_factory=set)


def slug(text: str) -> str:
    """The anchor that GitHub gives a heading."""
    return re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")


def plain(token: Token) -> str:
    """The words of a line, without its marks."""
    parts = (t.content for t in token.children or [] if t.type in ("text", "code_inline"))
    breaks = " " if any(t.type == "softbreak" for t in token.children or []) else ""
    return re.sub(r"\s+", " ", breaks.join(parts)).strip()


def _colored(code: str, language: str, _: Any) -> str:
    try:
        lexer = get_lexer_by_name(language or "text")
    except ClassNotFound:
        lexer = get_lexer_by_name("text")
    marked: str = highlight(code, lexer, HtmlFormatter(nowrap=True))
    return marked


def _target(link: str, page: Page) -> str:
    """Where a link of a Markdown file leads on the site."""
    if re.match(r"[a-z]+:", link):
        return link
    path, _, anchor = link.partition("#")
    if not path:
        page.links.append((page.name, anchor))
        return link
    if (file := (DOCS / path).resolve()).suffix == ".md" and file.parent == DOCS:
        page.links.append((file.stem, anchor))
        return f"{file.stem}.html" + (f"#{anchor}" if anchor else "")
    if not file.exists():
        raise SystemExit(f"docs/{page.name}.md links to {path}, which does not exist")
    if file.parent == DOCS:
        page.images.add(file.name)
        return file.name
    return CODE + str(file.relative_to(ROOT)) + (f"#{anchor}" if anchor else "")


def read(page: Page) -> None:
    """Fills in a page from its Markdown file."""
    parser = MarkdownIt("commonmark", {"highlight": _colored, "html": True}).enable("table")
    tokens = parser.parse((DOCS / f"{page.name}.md").read_text())
    heading = {"at": "", "head": "", "text": ""}
    for i, token in enumerate(tokens):
        for part in token.children or []:
            for name in ("href", "src"):
                if isinstance(link := part.attrs.get(name), str):
                    part.attrs[name] = _target(link, page)
            if part.type == "image":
                part.attrs["loading"] = "lazy"
        if token.type == "heading_open":
            words = plain(tokens[i + 1])
            if token.tag == "h1":
                page.title = words
                continue
            anchor = slug(words)
            token.attrs["id"] = anchor
            page.anchors.add(anchor)
            page.search.append(heading)
            heading = {"at": anchor, "head": words, "text": ""}
        elif token.type == "inline" and tokens[i - 1].type != "heading_open":
            words = plain(token)
            page.first = page.first or words
            heading["text"] = f"{heading['text']} {words}".strip()
    page.search.append(heading)
    body: str = parser.renderer.render(tokens, parser.options, {})
    body = re.sub(r"<h1>.*?</h1>\n?", "", body, count=1, flags=re.DOTALL)
    body = body.replace("<table>", '<div class="scroll"><table>')
    page.body = body.replace("</table>", "</table></div>")


def menu(pages: list[Page], here: str) -> str:
    out = []
    for section, names in SECTIONS.items():
        out.append(f"<h2>{section}</h2>\n<ul>")
        for page in (p for p in pages if p.name in names):
            current = ' aria-current="page"' if page.name == here else ""
            out.append(
                f'<li><a href="{page.name}.html"{current}>{html.escape(page.short)}</a></li>'
            )
        if section == "Compare":
            out.append('<li><a href="ebb.pdf">The paper (PDF)</a></li>')
        out.append("</ul>")
    return "\n".join(out)


def recorder() -> str:
    """The strip chart of the front page: power in the hour-long test of the gateway."""
    with (ROOT / "data/results/gateway-event-power.csv").open() as file:
        rows = list(csv.DictReader(file))
    size, wide, high = 20, 1200, 260  # Averages of 20 seconds.
    ends = [int(r["second"]) for r in rows if r["target_watts"]]
    limit = max(float(r["target_watts"]) for r in rows if r["target_watts"])
    rows = rows[60:]  # The first minute has hardly any requests yet.
    start, length = int(rows[0]["second"]), len(rows)

    def x(second: float) -> float:
        return wide * (second - start) / length

    def y(watts: float) -> float:
        return high * (1 - (watts - 20e3) / 20e3)

    def trace(name: str) -> str:
        points = []
        for i in range(0, length - size + 1, size):
            some = rows[i : i + size]
            mean = sum(float(r[name]) for r in some) / size
            points.append(f"{x(int(some[size // 2]['second'])):.1f} {y(mean):.1f}")
        return "M" + "L".join(points)

    left, right = x(min(ends)), x(max(ends))
    return (
        f'<svg viewBox="0 0 {wide} {high}" role="img" aria-label="Power of 16 servers. For half an '
        f'hour it is 20% lower than that of the same servers without Ebb.">'
        f'<path class="twin" d="{trace("watts_without_ebb")}"/>'
        f'<path class="limit" d="M{left:.1f} {y(limit):.1f}H{right:.1f}"/>'
        f'<path class="pen" pathLength="1" d="{trace("watts")}"/></svg>'
    )


def film() -> str:
    """The words of the film, for those who cannot see it."""
    lines = (DOCS / "film/words.txt").read_text().splitlines()
    return "".join(f"<p>{html.escape(line)}</p>" for line in lines)


def build(site: Path) -> list[Page]:
    """Writes the site, and stops if anything in it leads nowhere."""
    pages = [
        Page(name, short, section)
        for section, names in SECTIONS.items()
        for name, short in names.items()
    ]
    if missing := {p.stem for p in DOCS.glob("*.md")} ^ {p.name for p in pages}:
        raise SystemExit(f"docs/ and the menu do not agree about {', '.join(sorted(missing))}")
    for page in pages:
        read(page)
    anchors = {page.name: page.anchors for page in pages}
    for page in pages:
        for name, anchor in page.links:
            if name not in anchors or (anchor and anchor not in anchors[name]):
                raise SystemExit(f"docs/{page.name}.md links to {name}.md#{anchor}, not found")

    out = site / "docs"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    frame = Template((HERE / "page.html").read_text())
    for i, page in enumerate(pages):
        around = []
        for word, j in (("Before", i - 1), ("Next", i + 1)):
            if 0 <= j < len(pages):
                near = pages[j]
                kind = "next" if word == "Next" else "before"
                around.append(
                    f'<a class="{kind}" href="{near.name}.html"><span>{word}</span> '
                    f"{html.escape(near.short)}</a>"
                )
        text = frame.substitute(
            title=html.escape(page.title),
            about=html.escape(page.first[:200], quote=True),
            menu=menu(pages, page.name),
            body=f"<h1>{html.escape(page.title)}</h1>\n{page.body}",
            around=f'<nav class="around" aria-label="Pages">{"".join(around)}</nav>'
            f'<p class="edit"><a href="{CODE}docs/{page.name}.md">This page on GitHub</a></p>',
            kind="page",
        )
        (out / f"{page.name}.html").write_text(text)
        for image in page.images:
            shutil.copy(DOCS / image, out / image)
    front = Template((HERE / "front.html").read_text()).substitute(recorder=recorder(), film=film())
    (out / "index.html").write_text(
        frame.substitute(
            title="How Ebb works",
            about="Documentation of Ebb: how an AI data center can promise a power cut, keep it "
            "and prove it.",
            menu=menu(pages, ""),
            body=front,
            around="",
            kind="front",
        )
    )
    index = [
        {"page": page.name, "title": page.title, **part}
        for page in pages
        for part in page.search
        if part["head"] or part["text"]
    ]
    (out / "search.json").write_text(json.dumps(index, separators=(",", ":")))
    for name in ("docs.css", "docs.js"):
        shutil.copy(HERE / name, out / name)
    for name in ("paper/ebb.pdf", "film/ebb.mp4", "film/poster.png"):
        shutil.copy(DOCS / name, out)
    return pages


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path, help="the folder of the demo; docs/ is made in it")
    print(f"{len(build(parser.parse_args().site))} pages")
