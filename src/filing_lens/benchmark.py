"""Evaluate canonical passage retrieval with fixed issuer/date filters. Gold labels never enter search."""

import csv
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np

from .corpus import load_facts
from .ingest import verified_passages
from .retrieve import METHODS, Search, field_search, period_rank, slots, split_searches


@dataclass(frozen=True)
class Case:
    issuer: str
    period: str
    as_of: date
    tool: str
    question: str
    expected: tuple[Decimal, ...] | None


def questions(name: str = "questions") -> list[Case]:
    with Path(f"benchmarks/{name}.csv").open() as stream:
        return [
            Case(
                r["issuer"],
                r["period"],
                date.fromisoformat(r["as_of"]),
                r["tool"],
                r["question"],
                None if r["expected"] == "NA" else tuple(map(Decimal, r["expected"].split())),
            )
            for r in csv.DictReader(stream)
        ]


SAMPLES = {
    "development": ({"TSM", "AMD", "NVDA", "QCOM", "INTC"}, "questions", ""),
    "transfer": ({"TXN"}, "questions", "transfer-"),
    "stress": ({"AMZN", "LULU"}, "stress", "stress-"),
    "final": ({"CRM"}, "final", "final-"),
}


def retrieve_study(
    full: bool, neural: bool, out: Path, transfer: bool = False, *, sample: str = "development"
) -> dict:
    if transfer:
        sample = "transfer"
    issuers, dataset, prefix = SAMPLES[sample]
    facts = load_facts()
    if full:
        passages, locations = verified_passages()
    else:
        passages = [f.passage for f in facts]
        locations = {f.key: f.key for f in facts}
    methods = METHODS if neural else ("bm25",)
    passages = [p for p in passages if p.filing.issuer in issuers]
    engine = Search(passages, neural)
    rows = []
    for index, case in enumerate(questions(dataset), 1):
        if case.expected is None or case.issuer not in issuers:
            continue
        # A comparison needs both disclosures. For the earthquake require the original outlook
        # and both parts of the update. Deduplicate if two anchors share a single passage.
        required = {
            "compare": ["guidance", "actual"],
            "update": ["guidance", "margin_guidance", "update", "reaffirmed"],
        }.get(case.tool, [case.tool])
        labels = [
            f
            for f in facts
            if f.filing.issuer == case.issuer
            and f.period == case.period
            and f.kind in required
            and f.filing.available <= case.as_of
        ]
        if sorted(f.kind for f in labels) != sorted(required):
            raise ValueError(f"Check benchmark labels for question {index}")
        gold = {locations[f.key] for f in labels}
        ranks = engine.rank(case.question, case.issuer, case.as_of, methods)
        if full:
            args = case.issuer, case.period, case.as_of
            ranks.update(period_rank(engine, case.question, *args))
            if neural:
                filtered = engine.rank(
                    case.question, case.issuer, case.as_of, ("rerank",), period=case.period
                )
                ranks["period_rerank"] = filtered["rerank"]
            pair = split_searches(engine, *args)
            for n in range(1, 5):
                ranks[f"fixed_{n}"] = slots(*pair, n)
            ranks["field"] = field_search(engine, case.question, *args)
        for method, hits in ranks.items():
            keys = [p.key for p in hits]
            leakage = sum(
                p.filing.available > case.as_of or p.filing.issuer != case.issuer for p in hits
            )
            if leakage:
                raise RuntimeError(f"Ineligible hit on question {index}")
            rows.append(
                dict(
                    case=index,
                    issuer=case.issuer,
                    period=case.period,
                    as_of=str(case.as_of),
                    tool=case.tool,
                    method=method,
                    gold=sorted(gold),
                    hits=keys,
                    recall=len(gold.intersection(keys)) / len(gold),
                    complete=int(gold.issubset(keys)),
                    first=int(bool(gold.intersection(keys[:1]))),
                    violations=leakage,
                )
            )
    out.mkdir(parents=True, exist_ok=True)
    name = prefix + ("filings" if full else "cards") + ("" if neural else "-bm25")
    (out / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    result = summarize(rows)
    if sample in ("stress", "final"):
        result["swap_control"] = swap_control(rows)
    result["passages"] = len(passages)
    (out / f"{name}.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def swap_control(rows):
    """Score each target under the other three wordings at identical issuer/quarter/cutoff."""
    groups = defaultdict(list)
    for r in rows:
        groups[r["method"], r["issuer"], r["period"], r["as_of"]].append(r)
    swaps = defaultdict(list)
    for (method, *_), group in groups.items():
        if len(group) != 4 or {r["tool"] for r in group} != {
            "actual",
            "guidance",
            "compare",
            "operating",
        }:
            raise ValueError("Need four different intents at the same cutoff")
        for r in group:
            swaps[method].extend(
                set(r["gold"]) <= set(other["hits"]) for other in group if other is not r
            )
    return {
        method: {"complete": sum(scores), "trials": len(scores)} for method, scores in swaps.items()
    }


def summarize(rows: list[dict]) -> dict:
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["method"]].append(row)
    summary = {}
    for name, values in grouped.items():
        summary[name] = {
            "n": len(values),
            "hit@1": sum(r["first"] for r in values),
            "recall@5": round(float(np.mean([r["recall"] for r in values])), 4),
            "complete@5": sum(r["complete"] for r in values),
            "violations": sum(r["violations"] for r in values),
        }
    # Paired resampling keeps questions on the same issuer and fiscal period together.
    deltas = {}
    for method, values in grouped.items():
        if method == "bm25":
            continue
        groups = defaultdict(list)
        for a, b in zip(values, grouped["bm25"], strict=True):
            if a["case"] != b["case"]:
                raise ValueError("Paired questions differ")
            groups[(a["issuer"], a["period"])].append(a["complete"] - b["complete"])
        data = np.array([[sum(g), len(g)] for g in groups.values()])
        draws = np.random.default_rng(731).integers(len(data), size=(5000, len(data)))
        totals = data[draws].sum(axis=1)
        low, high = np.quantile(totals[:, 0] / totals[:, 1], [0.025, 0.975])
        deltas[method] = [round(float(x), 4) for x in (data[:, 0].sum() / len(values), low, high)]
    return {"methods": summary, "delta_complete_vs_bm25_with_95pct_interval": deltas}


def study_tools(
    full: bool, out: Path, local: bool = False, *, sample="original", rules=False
) -> dict:
    """Score the actual live path, including declines, quotations and direct lookups."""
    from .agent import LocalModel, ask
    from .desk import Desk, Request

    if local and rules:
        raise ValueError("Choose one router")
    desk = Desk(full=full)
    model = LocalModel() if local else None
    cases = questions("questions" if sample == "original" else sample)
    rows = []
    for i, c in enumerate(cases, 1):
        if local or rules:
            answer = ask(desk, model, c.question, c.issuer, c.period, c.as_of)
            tool = answer.route
        else:
            request = Request(issuer=c.issuer, period=c.period, as_of=c.as_of, tool=c.tool)
            answer = desk.run(request, c.question)
            tool = c.tool
        if any(
            f.filing.available > c.as_of or f.filing.issuer != c.issuer or f.period != c.period
            for f in answer.evidence
        ) or any(
            p.filing.available > c.as_of or p.filing.issuer != c.issuer for p in answer.context
        ):
            raise ValueError(f"Wrong evidence on case {i}")
        abstained = answer.numbers is None and answer.quote is None
        correct = (
            abstained if c.expected is None else (answer.numbers == c.expected and tool == c.tool)
        )
        rows.append(
            dict(
                case=i,
                predicted=tool,
                expected=c.tool,
                matched=tool == c.tool,
                correct=correct,
                abstained=abstained,
                scope_declined=answer.declined,
                should_abstain=c.expected is None,
                numeric=answer.numbers is not None,
                numbers=list(map(str, answer.numbers or ())),
                quote=answer.quote,
                sources=[f.key for f in answer.evidence] or [p.key for p in answer.context],
                fetched=list(answer.fetched),
            )
        )
    name = (
        ("" if sample == "original" else sample + "-")
        + ("local" if local else "rules" if rules else "typed")
        + ("-filings" if full else "-cards")
    )
    summary = dict(
        n=len(rows),
        matched=sum(r["matched"] for r in rows),
        correct=sum(r["correct"] for r in rows),
        withheld=sum(r["should_abstain"] for r in rows),
        withheld_correct=sum(r["abstained"] and r["should_abstain"] for r in rows),
        abstentions=sum(r["abstained"] for r in rows),
        scope_declined=[r["case"] for r in rows if r["scope_declined"]],
        numeric_answers=sum(r["numeric"] for r in rows),
        wrong_numeric=sum(r["numeric"] and not r["correct"] for r in rows),
        quotations=sum(r["quote"] is not None for r in rows),
        direct_lookup_answers=sum(bool(r["fetched"]) for r in rows),
        direct_lookup_comparisons=sum(
            bool(r["fetched"]) and r["expected"] == "compare" for r in rows
        ),
    )
    return write_study(out, name, rows, summary)


def write_study(out, name, rows, summary):
    out.mkdir(exist_ok=True, parents=True)
    (out / f"{name}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    (out / f"{name}.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def adversarial(out, model=None, *, rules=False, sample="adversarial"):
    """Score refusals, exact calculations and source-specific quotations separately."""
    from .agent import LocalModel, ask
    from .desk import Desk

    desk = Desk(full=True)
    if rules and model is not None:
        raise ValueError("The rule baseline cannot use model responses")
    if model is None and not rules:
        model = LocalModel()
    rows = []
    with Path(f"benchmarks/{sample}.csv").open() as handle:
        for i, c in enumerate(csv.DictReader(handle), 1):
            day = date.fromisoformat(c["as_of"])
            answer = ask(desk, model, c["question"], c["issuer"], c["period"], day)
            hit = answer.context[0] if answer.quote else None
            if any(
                f.filing.available > day
                or f.filing.issuer != c["issuer"]
                or f.period != c["period"]
                for f in answer.evidence
            ) or (
                hit
                and (
                    hit.filing.available > day
                    or hit.filing.issuer != c["issuer"]
                    or answer.quote not in hit.body
                )
            ):
                raise ValueError(f"Invalid source on probe {i}")
            if sample == "review":
                expected = {"quote": "quote", "decline": "abstain"}.get(c["expected"], "number")
            else:
                expected = "quote" if c["accession"] else "abstain"
            returned = (
                "number" if answer.numbers is not None else "quote" if answer.quote else "abstain"
            )
            correct = expected == returned
            if correct and expected == "number":
                correct = answer.numbers == (Decimal(c["expected"]),)
            if correct and expected == "quote":
                source_ok = (
                    hit.key == c["source"]
                    if sample == "review"
                    else hit.filing.accession == c["accession"]
                )
                correct = source_ok and c["required_text"] in answer.quote
            rows.append(
                dict(
                    case=i,
                    expected=expected,
                    returned=returned,
                    correct=correct,
                    predicted=answer.route,
                    source=hit.key if hit else None,
                    quote=answer.quote,
                    numbers=list(map(str, answer.numbers or ())),
                    evidence=[f.key for f in answer.evidence],
                )
            )
    summary = {}
    kinds = ("abstain", "quote", "number") if sample == "review" else ("abstain", "quote")
    for kind in kinds:
        sub = [r for r in rows if r["expected"] == kind]
        summary[kind] = dict(
            n=len(sub),
            correct=sum(r["correct"] for r in sub),
            wrong_answers=sum(not r["correct"] and r["returned"] != "abstain" for r in sub),
        )
    return write_study(out, ("rules-" if rules else "") + sample, rows, summary)


def follow_up(out: Path) -> dict:
    """After looking at both sets, test evidence allocation on the 24 known comparison tasks."""
    from .retrieve import paired_search

    passages, locations = verified_passages()
    engine = Search(passages)
    facts = load_facts()
    results = []
    for i, q in enumerate(questions(), 1):
        if q.tool != "compare" or q.expected is None:
            continue
        dated = [
            f
            for f in facts
            if f.filing.issuer == q.issuer
            and f.filing.available <= q.as_of
            and f.period == q.period
            and f.kind in ("guidance", "actual")
        ]
        gold = {locations[f.key] for f in dated}
        if len(gold) != 2:
            raise ValueError("Expected a separate forecast and result")
        one = period_rank(engine, q.question, q.issuer, q.period, q.as_of)["rows"]
        paired = paired_search(engine, q.issuer, q.period, q.as_of)
        a, b = ([p.key for p in hits] for hits in (one, paired))

        def carries_values(hits, dated):
            # A weaker criterion for repeated tables. A matching number might sit on the wrong row.
            return all(
                any(f.filing == p.filing and f.anchor in p.body for p in hits) for f in dated
            )

        results.append(
            dict(
                case=i,
                single_spans=carries_values(one, dated),
                paired_spans=carries_values(paired, dated),
                gold=sorted(gold),
                single=a,
                paired=b,
                single_complete=gold.issubset(a),
                paired_complete=gold.issubset(b),
            )
        )
    out.mkdir(parents=True, exist_ok=True)
    (out / "paired.jsonl").write_text("".join(json.dumps(row) + "\n" for row in results))
    return {
        "n": len(results),
        "single_spans": sum(x["single_spans"] for x in results),
        "paired_spans": sum(x["paired_spans"] for x in results),
        "single": sum(x["single_complete"] for x in results),
        "paired": sum(x["paired_complete"] for x in results),
    }
