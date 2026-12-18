"""Command-line interface. Run from the checkout so the input snapshot is explicit."""

import argparse
import json
from datetime import date
from pathlib import Path

from .agent import LocalModel, ask
from .benchmark import adversarial, follow_up, retrieve_study, study_tools
from .contract import TARGETS
from .corpus import NAMES, filings
from .desk import TOOLS, Desk, EvidenceGraph, Request
from .ingest import fetch, verified_passages
from .models import MODELS, weights
from .periods import fiscal_period
from .retrieve import METHODS, field_search, period_rank


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for label in ["demo", "ask", "search", "graph"]:
        p = sub.add_parser(label)
        p.add_argument("--issuer", choices=NAMES, default="TSM")
        p.add_argument(
            "--period", default="2025Q1", help="Issuer fiscal quarter, e.g. 2025Q1 or FY2025Q1"
        )
        p.add_argument("--as-of", type=date.fromisoformat, default=date(2025, 4, 18))
        if label != "graph":
            p.add_argument("--full", action="store_true", help="Use the downloaded HTML")
            p.add_argument(
                "--method",
                choices=(*METHODS, "period", "rows", *(("field",) if label == "search" else ())),
                default="bm25",
            )
        if label == "demo":
            p.add_argument("--tool", choices=TOOLS, default="compare")
            p.add_argument(
                "--operation", choices=sorted({op for _, op in TARGETS}), default="default"
            )
            p.add_argument("--budget", type=int, default=24000)
        elif label in ("ask", "search"):
            p.add_argument("question")
            if label == "ask":
                p.add_argument("--router", choices=("rules", "qwen"), default="rules")
    sub.add_parser("fetch", help="Download public SEC HTML using SEC_CONTACT")
    sub.add_parser("audit", help="Check SHA-256 hashes, locations and source spans")
    p = sub.add_parser("reconcile", help="Compare US statement cells to SEC XBRL")
    p.add_argument("--refresh", action="store_true", help="Recheck live SEC data in .cache")
    p = sub.add_parser("models")
    p.add_argument("names", nargs="+", choices=MODELS)
    p = sub.add_parser("evaluate")
    p.add_argument("--full", action="store_true")
    p.add_argument("--neural", action="store_true")
    split = p.add_mutually_exclusive_group()
    split.add_argument("--sample", choices=["stress", "final"])
    split.add_argument("--transfer", action="store_true", help="Use the separate TXN retrieval set")
    p.add_argument(
        "--suite",
        choices=[
            "retrieval",
            "typed",
            "local",
            "paired",
            "adversarial",
            "scope",
            "review",
            "timeline",
            "duplicates",
            "controls",
        ],
        default="retrieval",
    )
    p.add_argument("--out", type=Path, default=Path(".cache/results"))
    a = parser.parse_args()
    match a.command:
        case "models":
            for name in a.names:
                print(weights(name, download=True))
            return
        case "fetch":
            fetch()
            return
        case "audit":
            chunks, links = verified_passages()
            print(f"{len(filings())} exhibits, {len(chunks)} passages, {len(links)} checked spans")
            return
        case "reconcile":
            from .validation import reconcile, refresh

            print(
                json.dumps(
                    refresh(Path(".cache/statement_checks.csv")) if a.refresh else reconcile(),
                    indent=2,
                )
            )
            return
        case "evaluate":
            if (a.neural or a.transfer) and a.suite != "retrieval":
                parser.error("--neural and --transfer apply to retrieval only")
            if a.sample and a.suite not in ("retrieval", "typed", "local"):
                parser.error("--sample only applies to retrieval, typed and local")
            if a.suite in ("adversarial", "scope", "review"):
                result = adversarial(a.out, sample=a.suite)
            elif a.suite == "controls":
                from .controls import controls

                result = controls(a.out)
            elif a.suite == "duplicates":
                from .duplicates import rescore

                result = rescore(a.out)
            elif a.suite == "timeline":
                from .timeline import replay

                result = replay(a.out)
            elif a.suite == "paired":
                result = follow_up(a.out)
            elif a.suite == "retrieval":
                result = retrieve_study(
                    a.full, a.neural, a.out, a.transfer, sample=a.sample or "development"
                )
            else:
                result = study_tools(
                    a.full, a.out, a.suite == "local", sample=a.sample or "original"
                )
            print(json.dumps(result, indent=2))
            return
    tool, operation = getattr(a, "tool", "compare"), getattr(a, "operation", "default")
    if (tool, operation) not in TARGETS:
        parser.error(f"Operation {operation} is unavailable for {tool}")
    try:
        a.period = fiscal_period(a.period)
    except ValueError as error:
        parser.error(str(error))
    req = Request(issuer=a.issuer, period=a.period, as_of=a.as_of, tool=tool, operation=operation)
    if a.command == "graph":
        from .corpus import load_facts

        for start, relation, end in EvidenceGraph(load_facts(), a.as_of).edges(a.issuer, a.period):
            print(start, relation, end, sep="\t")
        return
    desk = Desk(full=a.full, neural=a.method in ("dense", "hybrid", "rerank"))
    if a.command == "search":
        if a.method == "field":
            hits = field_search(desk.search, a.question, a.issuer, a.period, a.as_of)
        elif a.method in ("period", "rows"):
            hits = period_rank(desk.search, a.question, a.issuer, a.period, a.as_of)[a.method]
        else:
            hits = desk.search.rank(a.question, a.issuer, a.as_of, (a.method,))[a.method]
        for hit in hits:
            print(f"\n{hit.key} · {hit.filing.url}\n{desk.by_id[hit.key].text}")
        return
    if a.command == "ask":
        model = LocalModel() if a.router == "qwen" else None
        answer = ask(desk, model, a.question, a.issuer, a.period, a.as_of, a.method)
    else:
        answer = desk.run(req, method=a.method, budget=a.budget)
    print(f"As of {a.as_of} UTC\n{answer.note}\n")
    if answer.quote:
        print(f"[1] {answer.context[0].key} · {answer.context[0].filing.url}")
    for n, f in enumerate(answer.evidence, 1):
        label = "Checked against" if answer.quote else f"[{n}]"
        print(f"{label} {desk.locations[f.key]} · {f.anchor} ({f.unit}) · {f.filing.url}")
    print("\nTrace · " + " → ".join(answer.trace))


if __name__ == "__main__":
    main()
