"""Restore nearby financial statement captions without moving frozen spans or table cells."""

import csv
import re
from dataclasses import dataclass, replace
from pathlib import Path

from .corpus import Passage


def statement_sources(passages: list[Passage]) -> dict[str, str]:
    """Classify table passages by their source heading, independent of any questions."""
    sources = {}
    for p in passages:
        if not p.is_table:
            continue
        for title in p.heading.split(" / "):
            if re.search(r"\bstatements? of (?:operations|income|earnings)\b", title, re.I):
                sources[p.key] = title
                break
    return sources


def cell_sources(root: Path = Path("data")) -> dict[str, str]:
    """Join the offline source labels to exact cells in the original location ledger."""
    with (root / "statement_sources.csv").open() as file:
        statements = {row["passage"] for row in csv.DictReader(file)}
    with (root / "locations.csv").open() as file:
        return {
            row["fact"]: "statement" if row["passage"] in statements else "cell"
            for row in csv.DictReader(file)
            if "/" in row["locator"]
        }


_SCALE = re.compile(r"\bin (thousands|millions|billions)\b", re.I)
_TITLE = re.compile(
    r"(?:statements? of |balance sheets?|financial results|earnings summary|"
    r"financial highlights|(?:fiscal )?20\d\d summary)",
    re.I,
)


@dataclass(frozen=True)
class Caption:
    source: str
    text: str
    scale: str | None


def preceding_caption(previous: list[Passage]) -> Caption | None:
    """Read a short, adjacent caption, stopping at unrelated prose or a table boundary."""
    lines = [(p.key, line) for p in previous for line in p.body.splitlines()]
    scale = source = None
    parts = []
    for key, line in reversed(lines[-4:]):
        if len(line) > 150:
            break
        match = _SCALE.search(line)
        if match:
            source = key
            scale = match[1].lower()
            parts.append(line)
        elif _TITLE.search(line):
            parts.append(line)
            source = source or key
            break
        elif line.strip("() ").lower() != "unaudited":
            break
    if source:
        return Caption(source, " / ".join(reversed(parts)), scale)
    return None


def table_captions(passages: list[Passage]) -> dict[str, Caption]:
    """A continuation inherits only its own table's caption in the same exhibit."""
    captions = {}
    previous = []
    current = None
    caption = None
    for p in passages:
        if previous and previous[-1].filing != p.filing:
            previous.clear()
        if not p.is_table:
            previous = [*previous[-1:], p]
            current = None
            continue
        table = (p.filing.accession, p.cells[0][0]) if p.cells else None
        if table is None or table != current:
            caption = preceding_caption(previous)
        if caption:
            captions[p.key] = caption
        current = table
        previous.clear()
    return captions


def attach_captions(passages: list[Passage], captions: dict[str, Caption]) -> list[Passage]:
    return [
        replace(p, heading=f"{p.heading} / {captions[p.key].text}") if p.key in captions else p
        for p in passages
    ]
