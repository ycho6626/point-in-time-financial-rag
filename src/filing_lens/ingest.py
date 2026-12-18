"""Download allowlisted SEC exhibits and split HTML without mixing table rows or headings."""

import os
import re
import time
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from .corpus import Filing, Passage, filings


def sec_contact(env_file: Path) -> str:
    contact = os.environ.get("SEC_CONTACT", "")
    if not contact and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith("SEC_CONTACT="):
                contact = line.split("=", 1)[1].strip().strip("'\"")
    if not re.fullmatch(r"[\x20-\x7e]+@[\x21-\x7e]+", contact):
        raise ValueError("Supply a name and email in SEC_CONTACT. See .env.example.")
    return contact


def fetch(root: Path = Path("data"), env_file: Path = Path(".env")) -> None:
    contact = sec_contact(env_file)
    raw = root / "raw"
    raw.mkdir(exist_ok=True, parents=True)
    # Contact is sent only to validated SEC URLs. Never forward it through a redirect.
    with httpx.Client(
        headers={"User-Agent": contact}, timeout=30, follow_redirects=False
    ) as client:
        for f in filings(root):
            path = raw / f"{f.accession}.html"
            if path.exists():
                continue
            time.sleep(0.55)
            response = client.get(f.url)
            response.raise_for_status()
            body = response.content
            if b"<html" not in body.lower() or b"undeclared automated tool" in body.lower():
                raise ValueError(f"Unexpected response for {f.accession}")
            with path.open("xb") as stream:
                stream.write(body)
            print(f"Saved {f.accession}")


def clean(text: str) -> str:
    return " ".join(text.split()).replace("$ ", "$").replace(" %", "%")


def table_rows(table):
    """Expand spans to physical grid coordinates before dropping decorative columns."""
    occupied = {}
    rows = []
    for i, tr in enumerate(table.find_all("tr")):
        if tr.find_parent("table") is not table:
            continue
        values = {}
        col = 0
        previous = None
        for cell in tr.find_all(["th", "td"], recursive=False):
            width = max(1, int(cell.get("colspan", 1)))
            while occupied.get(col, 0) > i:
                col += 1
            height = int(cell.get("rowspan", 1))
            if height > 1:
                for c in range(col, col + width):
                    occupied[c] = i + height
            value = clean(cell.get_text(" ", strip=True))
            if value:
                # Adjacent symbol cells belong to the amount. Never cross a blank cell.
                if previous is not None and (values[previous] in ("$", "US$") or value == "%"):
                    values[previous] += value
                else:
                    values[col] = value
                    previous = col
            else:
                previous = None
            col += width
        if values:
            rows.append((i, values, bool(tr.find("th"))))
    # Retain a blank if the column carries information anywhere else in this table.
    columns = sorted({col for _, values, _ in rows for col in values})
    for index, values, explicit in rows:
        line = " | ".join(values.get(c, "") for c in columns)
        yield index, values, line, explicit


def table_blocks(table, number, limit):
    """Keep financial rows intact and repeat column labels when a table spans passages."""
    headers, block, cells = [], [], []
    in_header = True
    for index, values, line, explicit in table_rows(table):
        # These exhibits use td even for multi-level dates and accounting bases.
        header = explicit or (
            in_header
            and index < 7
            and len(line) < limit // 2
            and re.search(
                r"\b(?:gaap|q[1-4]|quarter|quarters|months ended|trailing|20\d\d|"
                r"guidance|y/y|in millions|in thousands|change|unaudited|qct|qtl)\b",
                line,
                re.I,
            )
            and not re.search(r"\$\d|\d+%|\b\d{1,3},\d{3}\b", line)
        )
        if header:
            headers.append(line)
        else:
            in_header = False
        if cells and len("\n".join([*block, line])) > limit:
            yield "\n".join(block), tuple(cells)
            block, cells = headers.copy(), []
        block.append(line)
        if not header:
            cells.extend((number, index, c, text) for c, text in values.items())
    if block:
        yield "\n".join(block), tuple(cells)


def parse_html(filing: Filing, html: bytes, limit: int = 720) -> list[Passage]:
    """Carry genuine section transitions and visible column headers into each passage."""
    if limit < 80:
        raise ValueError("Use at least 80 characters")
    soup = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    for node in soup.select("script, style, noscript, ix\\:hidden, head"):
        node.decompose()
    heading = [filing.issuer]
    output: list[Passage] = []
    block: list[str] = []

    def emit(body, cells=(), table=False):
        key = f"{filing.accession}:p{len(output)}"
        output.append(Passage(filing, key, " / ".join(heading), body, cells, table))

    def flush():
        if block:
            emit("\n".join(block))
            block.clear()

    tags = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "div", "table"]
    table_index = 0
    for node in soup.find_all(tags):
        if node.find_parent("table"):
            continue
        if node.name == "table":
            flush()
            for body, cells in table_blocks(node, table_index, limit):
                emit(body, cells, True)
            table_index += 1
            heading = [filing.issuer]
            continue
        if node.find(tags):
            continue
        line = clean(node.get_text(" ", strip=True))
        if not line:
            continue
        is_heading = node.name.startswith("h")
        if is_heading or (
            len(line) < 145
            and re.search(
                r"(?i)^(?:(?:current|business|financial) )?outlook$|"
                r"^(?:based on .*|.*outlook for .*quarter.*)as follows:?$|"
                r"^(?:quarterly results|(?:.* )?highlights|financial guidance|"
                r"conference call(?: information)?|about .{1,50}|forward-looking statements)$",
                line,
            )
        ):
            flush()
            level = int(node.name[1]) if is_heading else 1
            heading = heading[:level] + [line]
            continue
        while len(line) > limit:
            cut = line.rfind(" ", limit // 2, limit + 1)
            cut = limit if cut < 0 else cut
            flush()
            emit(line[:cut])
            line = line[cut:].lstrip()
        if sum(len(x) + 1 for x in block) + len(line) > limit:
            flush()
        if line:
            block.append(line)
    flush()
    return output


def verify_location(fact, passage, locator: str):
    """Compare the designated cell or character range, never any matching substring."""
    if fact.filing != passage.filing:
        raise ValueError(f"Wrong exhibit for {fact.key}")
    if passage.is_table:
        table, row, column = map(int, locator.split("/"))
        valid = (table, row, column, fact.anchor) in passage.cells
    else:
        start, stop = map(int, locator.split(":"))
        valid = 0 <= start < stop <= len(passage.body) and passage.body[start:stop] == fact.anchor
    if not valid:
        raise ValueError(f"Source location does not support {fact.key} at {locator}")


def verified_passages(root: Path = Path("data")) -> tuple[list[Passage], dict[str, str]]:
    """Audit frozen HTML and exact anchor locations, separately from ranking."""
    import csv
    import hashlib

    from .corpus import load_facts

    with (root / "locations.csv").open() as src:
        rows = list(csv.DictReader(src))
    ids = {r["fact"]: r["passage"] for r in rows}
    facts = {f.key: f for f in load_facts(root)}
    if len(ids) != len(rows) or set(ids) != set(facts):
        raise ValueError("Expected one location per fact")
    hashes = dict(line.split()[::-1] for line in (root / "sha256.txt").read_text().splitlines())
    passages = []
    for filing in filings(root):
        path = root / "raw" / f"{filing.accession}.html"
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != hashes[path.name]:
            raise ValueError(f"Source changed. Review {path.name} before updating any labels.")
        passages.extend(parse_html(filing, body))
    by_key = {p.key: p for p in passages}
    for row in rows:
        verify_location(facts[row["fact"]], by_key[row["passage"]], row["locator"])
    return passages, ids
