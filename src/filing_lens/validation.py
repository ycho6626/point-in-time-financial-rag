"""Retrospective comparison to tagged statements. Never imported by the answering path."""

import csv
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import httpx

from .corpus import filings, load_facts
from .ingest import sec_contact

REVENUE = "RevenueFromContractWithCustomerExcludingAssessedTax"


def series(fact):
    if fact.kind == "operating":
        return "OperatingIncomeLoss"
    return "Revenues" if fact.filing.issuer in ("QCOM", "NVDA") else REVENUE


def targets():
    return {
        f.key: f
        for f in load_facts()
        if f.kind in ("actual", "operating") and f.filing.issuer != "TSM"
    }


def select_quarter(rows, period, released):
    """Use the original report for this fiscal year. Derive Q4 from FY less nine months."""
    quarter = period[4:]

    def select(fp, form, minimum, maximum, reference=released, lag=(0, 80)):
        candidates = [
            x
            for x in rows
            if (x["fp"], x["form"]) == (fp, form)
            and lag[0] <= (reference - date.fromisoformat(x["end"])).days <= lag[1]
            and 0 <= (date.fromisoformat(x["filed"]) - date.fromisoformat(x["end"])).days <= 100
            and minimum
            <= (date.fromisoformat(x["end"]) - date.fromisoformat(x["start"])).days
            <= maximum
        ]
        if not candidates:
            raise ValueError(f"No matching {form} for {period}")
        # A reporting-year field can differ from the issuer's fiscal label.
        # Require one matching original filing and duration, keep the raw year for review.
        if len(candidates) != 1:
            raise ValueError(f"Ambiguous {form} for {period}")
        return candidates[0]

    if quarter != "Q4":
        return [select(quarter, "10-Q", 80, 100)]
    annual = select("FY", "10-K", 350, 375)
    ytd = select("Q3", "10-Q", 260, 285, date.fromisoformat(annual["end"]), (80, 100))
    if (
        annual["start"] != ytd["start"]
        or not 80
        <= (date.fromisoformat(annual["end"]) - date.fromisoformat(ytd["end"])).days
        <= 100
    ):
        raise ValueError("Inconsistent annual and year-to-date periods")
    return [annual, ytd]


def reconcile(path=Path("data/statement_checks.csv")):
    expected = targets()
    with path.open() as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != len(expected) or {r["fact"] for r in rows} != set(expected):
        raise ValueError("Missing or duplicate statement checks")
    differences = {}
    for row in rows:
        fact = expected[row["fact"]]
        value = Decimal(row["usd"]) - Decimal(row["nine_months_usd"] or "0")
        difference = value / 1_000_000 - fact.values[0]
        if difference:
            differences[fact.key] = str(difference)
        # If three amounts were independently rounded, the discrepancy is at most
        # 1.5 reporting units. Directly reported quarters must agree exactly.
        unit = Decimal("0.001") if fact.unit == "USD k" else Decimal(1)
        tolerance = unit * Decimal("1.5") if fact.period.endswith("Q4") else 0
        if (
            row["tag"] != series(fact)
            or row["period"] != fact.period
            or bool(row["nine_months_usd"]) != fact.period.endswith("Q4")
            or abs(difference) > tolerance
        ):
            raise ValueError(f"Reconcile {fact.key} with {row['accession']}")
    return {
        "checked": len(rows),
        "exact": len(rows) - len(differences),
        "derived_minus_release_usd_m": differences,
    }


def refresh(out: Path):
    """Recheck timestamps and export independently selected statement cells for review."""
    with httpx.Client(
        headers={"User-Agent": sec_contact(Path(".env"))}, timeout=35, follow_redirects=False
    ) as client:

        def get(suffix):
            time.sleep(0.55)
            response = client.get("https://data.sec.gov/" + suffix)
            response.raise_for_status()
            return response.json()

        history = {}
        for f in filings():
            if f.cik not in history:
                recent = get(f"submissions/CIK{f.cik:010d}.json")["filings"]["recent"]
                history[f.cik] = dict(
                    zip(recent["accessionNumber"], recent["acceptanceDateTime"], strict=True)
                )
            if datetime.fromisoformat(history[f.cik][f.accession]) != f.accepted:
                raise ValueError(f"Review acceptance for {f.accession}")
        data = {}
        for f in targets().values():
            key = (f.filing.cik, series(f))
            if key not in data:
                data[key] = get(f"api/xbrl/companyconcept/CIK{key[0]:010d}/us-gaap/{key[1]}.json")[
                    "units"
                ]["USD"]
    return export(data, out)


def export(data, out: Path):
    rows = []
    for fact in targets().values():
        tag = series(fact)
        first, *rest = select_quarter(
            data[fact.filing.cik, tag], fact.period, fact.filing.accepted.date()
        )
        prior = rest[0] if rest else {}
        rows.append(
            dict(
                fact=fact.key,
                period=fact.period,
                tag=tag,
                accession=first["accn"],
                tagged_fy=first["fy"],
                filed=first["filed"],
                start=first["start"],
                end=first["end"],
                usd=first["val"],
                nine_months_accession=prior.get("accn"),
                nine_months_usd=prior.get("val"),
                nine_months_end=prior.get("end"),
            )
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return reconcile(out)
