"""Post hoc experiments. Keep the published rankings and the assessment labels fixed."""

import json
import re
from collections import defaultdict
from pathlib import Path

from .benchmark import SAMPLES, adversarial, questions, study_tools, write_study
from .corpus import load_facts
from .ingest import verified_passages
from .retrieve import Search, field_search
from .tables import attach_captions, table_captions


def controls(out: Path) -> dict:
    """Run all added controls using the exhibits, without models or network calls."""
    return {
        "retrieval": field_controls(out),
        "rules": {
            sample: study_tools(True, out, sample=sample, rules=True)
            for sample in ("original", "stress", "final")
        },
        "probes": {
            name: adversarial(out, rules=True, sample=name)
            for name in ("adversarial", "scope", "review")
        },
    }


def field_controls(out: Path) -> dict:
    passages, locations = verified_passages()
    captions = table_captions(passages)
    augmented = attach_captions(passages, captions)
    by_key = {p.key: p for p in augmented}
    statements = {
        (f.filing.issuer, f.period, f.kind): f
        for f in load_facts()
        if f.kind in ("actual", "operating")
    }
    rows = []
    for sample in ("stress", "final"):
        symbols, dataset, _ = SAMPLES[sample]
        original, indexed = (
            Search([p for p in corpus if p.filing.issuer in symbols])
            for corpus in (passages, augmented)
        )
        trials = []
        for i, q in enumerate(questions(dataset), 1):
            # These two samples have only revenue and operating income questions.
            metric = (
                "operating income"
                if re.search(
                    r"operating (?:income|profit)|income from operations", q.question, re.I
                )
                else "revenue"
            )
            trials.append(
                dict(
                    sample=sample,
                    case=i,
                    issuer=q.issuer,
                    period=q.period,
                    as_of=str(q.as_of),
                    metric=metric,
                    full=rank(original, q.question, q),
                    short=rank(original, metric, q),
                    indexed=rank(indexed, q.question, q),
                )
            )

        # Join labels only after the three searches. Replaying the frozen list
        # catches changes in parsing, filtering, corpus composition and tie breaks.
        path = Path(f"results/{sample}-filings.jsonl")
        saved = [
            r for r in map(json.loads, path.read_text().splitlines()) if r["method"] == "field"
        ]
        for t, r in zip(trials, saved, strict=True):
            if t["full"] != r["hits"] or any(
                t[k] != r[k] for k in ("case", "issuer", "period", "as_of")
            ):
                raise ValueError("Recomputed ranking differs from the frozen field run")
            t.update(tool=r["tool"], gold=r["gold"], statement=None, caption=None)
            if r["tool"] != "guidance":
                kind = "actual" if r["tool"] == "compare" else r["tool"]
                fact = statements[r["issuer"], r["period"], kind]
                statement = locations[fact.key]
                caption = captions[statement]
                if (
                    statement not in r["gold"]
                    or caption.text not in by_key[statement].heading
                    or by_key[caption.source].filing != fact.filing
                    or caption.scale != {"USD k": "thousands", "USD m": "millions"}[fact.unit]
                ):
                    raise ValueError(f"Statement or scale mismatch on {fact.key}")
                t.update(statement=statement, caption=caption.source, scale=caption.scale)
            rows.append(t)
    return write_study(out, "field-controls", rows, summarize_controls(rows))


def rank(engine, text, case):
    hits = field_search(engine, text, case.issuer, case.period, case.as_of)
    if len(hits) > 5 or any(
        p.filing.issuer != case.issuer or p.filing.available > case.as_of for p in hits
    ):
        raise ValueError("Invalid control ranking")
    return [p.key for p in hits]


def summarize_controls(rows):
    """Rescore saved rankings offline. Swaps stay inside one issuer, quarter and cutoff."""
    result = {}
    for sample in ("stress", "final"):
        trials = [r for r in rows if r["sample"] == sample]
        groups = defaultdict(list)
        for r in trials:
            groups[r["issuer"], r["period"], r["as_of"]].append(r)
        swaps = []
        for group in groups.values():
            if len(group) != 4 or {r["tool"] for r in group} != {
                "guidance",
                "actual",
                "compare",
                "operating",
            }:
                raise ValueError("Expected four distinct questions at one cutoff")
            revenue = [r for r in group if r["tool"] != "operating"]
            swaps.extend(
                set(r["gold"]) <= set(other["full"])
                for r in revenue
                for other in revenue
                if other is not r
            )

        successful = [r for r in trials if set(r["gold"]) <= set(r["full"])]
        with_statement = [r for r in successful if r["statement"]]
        result[sample] = dict(
            n=len(trials),
            full=len(successful),
            metric_only=sum(set(r["gold"]) <= set(r["short"]) for r in trials),
            indexed_captions=sum(set(r["gold"]) <= set(r["indexed"]) for r in trials),
            revenue_n=sum(r["tool"] != "operating" for r in trials),
            revenue_own=sum(r["tool"] != "operating" for r in successful),
            swap_n=len(swaps),
            revenue_swapped=sum(swaps),
            successful_with_statement=len(with_statement),
            separate_caption_in_hits=sum(r["caption"] in r["full"] for r in with_statement),
            statements_with_attached_scale=sum(bool(r.get("scale")) for r in with_statement),
        )
    return result
