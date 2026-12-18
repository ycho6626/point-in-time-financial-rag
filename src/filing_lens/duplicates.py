"""Post hoc sensitivity to duplicate Salesforce outlooks in the earnings highlights."""

import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from .benchmark import write_study
from .corpus import load_facts
from .ingest import verified_passages


def duplicate_outlooks(passages, locations, facts):
    """Require both endpoints, quarter, fiscal year, metric and guidance on the same line."""
    labels = {
        f.filing.accession: f for f in facts if f.filing.issuer == "CRM" and f.kind == "guidance"
    }
    result = defaultdict(set)
    for p in passages:
        f = labels.get(p.filing.accession)
        if not f or p.is_table:
            continue
        ordinal = ["first", "second", "third", "fourth"][int(f.period[-1]) - 1]
        prefix = rf"{ordinal} quarter FY{f.period[2:4]} revenue guidance"
        for line in p.body.splitlines():
            if not re.search(prefix, line, re.I):
                continue
            amounts = [
                Decimal(x) * 1000 for x in re.findall(r"\$(\d+(?:\.\d+)?) billion\b", line, re.I)
            ]
            if tuple(amounts) == f.values:
                result[locations[f.key]].add(p.key)
    return result


def rescore(out: Path):
    passages, locations = verified_passages()
    alternatives = duplicate_outlooks(passages, locations, load_facts())
    # Use the recorded rankings, never re-query using the discovered alternatives.
    path = out / "final-filings.jsonl"
    if not path.exists():
        path = Path("results/final-filings.jsonl")
    rows = []
    groups = defaultdict(list)
    for r in map(json.loads, path.read_text().splitlines()):
        hits = set(r["hits"])
        extra = sorted({p for key in r["gold"] for p in alternatives.get(key, ()) if p in hits})
        ok = all(key in hits or alternatives.get(key, set()) & hits for key in r["gold"])
        row = dict(
            case=r["case"],
            tool=r["tool"],
            method=r["method"],
            strict=r["complete"],
            expanded=int(ok),
            additional_hits=extra,
        )
        rows.append(row)
        groups[r["method"]].append(row)
    summary = {
        k: dict(
            strict=sum(x["strict"] for x in group),
            expanded=sum(x["expanded"] for x in group),
            comparisons=sum(x["expanded"] for x in group if x["tool"] == "compare"),
        )
        for k, group in groups.items()
    }
    return write_study(out, "duplicates", rows, summary)
