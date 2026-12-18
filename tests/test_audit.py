"""Rescore saved outputs offline and trace the supplemental historical observations."""

import csv
import json
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean

import pytest

from filing_lens.benchmark import questions
from filing_lens.corpus import filings, previous_period
from filing_lens.desk import Desk
from filing_lens.history import Comparative, extend_history, read_column


def records(name):
    return [json.loads(line) for line in Path(f"results/{name}.jsonl").read_text().splitlines()]


@pytest.mark.parametrize("router", ["typed", "rules", "local"])
def test_saved_numbers_reproduce_decisions_without_inference(router):
    correct = withheld = 0
    for sample, prefix in [("questions", ""), ("stress", "stress-"), ("final", "final-")]:
        rows = records(prefix + router + "-filings")
        for i, (q, r) in enumerate(zip(questions(sample), rows, strict=True), 1):
            values = tuple(map(Decimal, r["numbers"])) or None
            assert r["case"] == i and not r["quote"]
            assert r["numeric"] == bool(values) and r["abstained"] == (values is None)
            if values:
                assert values == q.expected and r["predicted"] == q.tool and r["sources"]
                correct += 1
            elif q.expected is None:
                withheld += 1
            assert r["correct"] == (values == q.expected)
    assert (correct, withheld) == (162 if router == "local" else 177, 6)


@pytest.mark.parametrize("prefix", ["rules-", ""])
def test_saved_probe_outputs_include_the_sentence_and_source(prefix):
    for suite in ("review", "adversarial", "scope"):
        with Path(f"benchmarks/{suite}.csv").open() as stream:
            rows = zip(csv.DictReader(stream), records(prefix + suite), strict=True)
            for q, r in rows:
                if r["quote"]:
                    assert q["required_text"] and q["required_text"] in r["quote"]
                    if suite == "review":
                        assert r["source"] == q["source"]
                        assert (
                            r["evidence"]
                            and r["evidence"][0].split(":")[0] == r["source"].split(":")[0]
                        )
                    else:
                        assert r["source"].split(":")[0] == q["accession"]
                    assert r["returned"] == "quote" and r["correct"] and not r["numbers"]
                elif r["numbers"]:
                    assert list(map(Decimal, r["numbers"])) == [Decimal(q["expected"])]
                    assert r["returned"] == "number" and r["correct"] and r["evidence"]
                else:
                    assert r["returned"] == "abstain" and not r["source"] and not r["evidence"]
                    expected = (
                        q["expected"] == "decline" if suite == "review" else not q["accession"]
                    )
                    assert r["correct"] == expected


def test_expanded_sample_has_dated_and_distinct_sources():
    sources = {f.accession: f for f in filings()}
    with Path("data/comparatives.csv").open() as stream:
        cells = {r["passage"] + "#" + r["locator"]: r for r in csv.DictReader(stream)}
    used = set()
    original, expanded = records("timeline"), records("expanded")
    assert len(expanded) == 48 and len(cells) == 11
    for old, row in zip(original, expanded, strict=True):
        for key, value in old.items():
            if value is not None:
                assert row[key] == value
        for lag, key in [(4, "seasonal"), (5, "lag_five")]:
            if old[key] is not None or row[key] is None:
                continue
            cell = cells[row[key + "_source"]]
            used.add(row[key + "_source"])
            source = sources[cell["passage"].split(":")[0]]
            period = row["period"]
            for _ in range(lag):
                period = previous_period(period)
            assert period == cell["period"] and source.issuer == row["issuer"]
            assert str(source.available) <= row["forecast_date"]
            value = Decimal(cell["anchor"].replace("$", "").replace(",", ""))
            assert Decimal(row[key]) == value / (1000 if cell["unit"] == "USD k" else 1)
        if row["growth_adjusted"] is not None:
            assert Decimal(row["growth_adjusted"]) == (
                Decimal(row["seasonal"]) * Decimal(row["previous"]) / Decimal(row["lag_five"])
            )
    assert used == cells.keys()
    summary = json.loads(Path("results/expanded.json").read_text())
    for key, n, wins, alt in [
        ("growth_adjusted", 23, 14, "baseline"),
        ("seasonal", 24, 23, "last_year"),
    ]:
        pairs = [row for row in expanded if row[key] is not None]
        assert len(pairs) == summary[key]["matched"] == n
        errors = {}
        for forecast, label in [(key, alt), ("mid", "midpoint")]:
            errors[forecast] = [abs(Decimal(r[forecast]) / Decimal(r["sales"]) - 1) for r in pairs]
            assert (
                round(float(100 * mean(errors[forecast])), 3) == summary[key][label + "_mape_pct"]
            )
        assert (
            sum(a < b for a, b in zip(errors["mid"], errors[key], strict=True))
            == wins
            == summary[key]["midpoint_wins"]
        )


def test_midpoint_advantage_with_each_issuer_omitted():
    """Keep the matched observations fixed except for the excluded issuer."""
    sample = [r for r in records("expanded") if r["growth_adjusted"] is not None]
    counts = Counter(r["issuer"] for r in sample)
    assert counts["AMZN"] == 8 and sorted(counts.values()) == [1, 1, 1, 1, 1, 5, 5, 8]

    def advantage(row):
        sales = Decimal(row["sales"])
        baseline = abs(Decimal(row["growth_adjusted"]) - sales)
        midpoint = abs(Decimal(row["mid"]) - sales)
        return 100 * (baseline - midpoint) / sales

    estimates = [mean(advantage(r) for r in sample if r["issuer"] != issuer) for issuer in counts]
    assert round(min(estimates), 2) == Decimal("0.40")
    assert round(max(estimates), 2) == Decimal("1.16")


def test_no_backdating_a_comparative_or_replacing_an_existing_label():
    row = next(r for r in records("timeline") if r["issuer"] == "AMD" and r["period"] == "2025Q4")
    issued = date.fromisoformat(row["forecast_date"])
    for offset, eligible in [(1, False), (0, True)]:
        cell = Comparative("earlier quarter", issued + timedelta(days=offset), Decimal(1))
        new = extend_history([row], {("AMD", "2024Q3"): cell, ("AMD", "2024Q4"): cell})[0]
        assert (new["lag_five"] == "1") == eligible
        assert new["seasonal"] == row["seasonal"]
    assert row["lag_five"] is None


@pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")
def test_a_year_end_statement_cannot_supply_the_annual_column():
    desk = Desk(full=True)
    with Path("data/comparatives.csv").open() as stream:
        row = next(r for r in csv.DictReader(stream) if r["period"] == "2024Q4")
    p = desk.by_id[row["passage"]]
    assert read_column(p, row).sales == 10244
    # These headers share the same year-end date and row label.
    with pytest.raises(ValueError, match="duration"):
        read_column(p, dict(row, locator="13/6/36", anchor="38,962"))
    for bad in ({"unit": "USD k"}, {"label": "Licensing"}, {"header": "September 28, 2025"}):
        with pytest.raises(ValueError):
            read_column(p, row | bad)
