"""Post hoc forecast inputs from comparative columns. Never indexed as answer facts."""

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .corpus import Passage, previous_period


@dataclass(frozen=True)
class Comparative:
    source: str
    available: date
    sales: Decimal


def read_column(passage: Passage, row: dict[str, str]) -> Comparative:
    """Check the exact cell, its row, period headers and units against the archived release."""
    table, index, col = map(int, row["locator"].split("/"))
    anchor, label = row["anchor"], row["label"]
    expected = {(table, index, col, anchor), (table, index, 0, label)}
    if not expected.issubset(passage.cells):
        raise ValueError("Missing comparative cell or row label")

    # table_rows preserves blank columns and repeats the header above each block.
    grid = [[value.strip() for value in line.split("|")] for line in passage.body.splitlines()]
    matches = [
        (i, j)
        for i, line in enumerate(grid)
        if line[0] == label
        for j, value in enumerate(line)
        if value == anchor
    ]
    if len(matches) != 1:
        raise ValueError("Ambiguous comparative column")
    i, j = matches[0]
    dates = [line for line in grid[:i] if line[j] == row["header"]]
    if len(dates) != 1:
        raise ValueError("Wrong period header")
    if row["group"]:
        # Merged duration headings may start to the left of the dates. Each
        # annotated group here covers a pair of current and prior year dates.
        groups = [cell for cell in grid[0] if cell and not cell.isdigit()]
        columns = [k for k, cell in enumerate(dates[0]) if cell and k > 0]
        if len(columns) != 2 * len(groups) or groups[columns.index(j) // 2] != row["group"]:
            raise ValueError("Wrong duration group")

    scale, divisor = {"USD m": ("millions", 1), "USD k": ("thousands", 1000)}[row["unit"]]
    if scale not in passage.text.lower() and not (scale == "millions" and "($M)" in label):
        raise ValueError("Unverified comparative scale")
    value = Decimal(anchor.lstrip("$").replace(",", "")) / divisor
    if value <= 0 or not passage.filing.reported or row["period"] >= passage.filing.reported:
        raise ValueError("Expected a positive historical sale from an earlier quarter")
    return Comparative(f"{passage.key}#{row['locator']}", passage.filing.available, value)


def comparatives(desk):
    historical = {}
    with Path("data/comparatives.csv").open() as file:
        for row in csv.DictReader(file):
            p = desk.by_id[row["passage"]]
            key = p.filing.issuer, row["period"]
            if key in historical:
                raise ValueError("Duplicate historical quarter")
            historical[key] = read_column(p, row)
    return historical


def growth_forecast(row):
    """Apply the latest observed annual growth to last year's same quarter."""
    if any(row[k] is None for k in ("seasonal", "previous", "lag_five")):
        return None
    return str(Decimal(row["seasonal"]) * Decimal(row["previous"]) / Decimal(row["lag_five"]))


def extend_history(rows, historical):
    """Fill missing lags only, preserving the original matched sample and its sources."""
    expanded = []
    for original in rows:
        row = original.copy()
        target = row["period"]
        last_year = f"{int(target[:4]) - 1}{target[4:]}"
        for field, period in (("seasonal", last_year), ("lag_five", previous_period(last_year))):
            cell = historical.get((row["issuer"], period))
            if (
                row[field] is None
                and cell
                and cell.available <= date.fromisoformat(row["forecast_date"])
            ):
                row[field] = str(cell.sales)
                row[field + "_source"] = cell.source
        row["growth_adjusted"] = growth_forecast(row)
        expanded.append(row)
    return expanded
