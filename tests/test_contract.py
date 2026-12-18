"""Vary one dimension of a request at a time, including the selector and cutoff."""

import csv
import json
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from filing_lens.agent import ask
from filing_lens.contract import TARGETS, Request, Window
from filing_lens.corpus import Passage
from filing_lens.desk import Desk, EvidenceGraph, calculate
from filing_lens.intent import normalize_request, parse_intent
from filing_lens.retrieve import Search


@pytest.fixture(scope="module")
def desk():
    return Desk()


def propose(tool):
    return lambda *_: json.dumps({"tool": tool})


def timeline():
    return [json.loads(line) for line in Path("results/timeline.jsonl").read_text().splitlines()]


def test_explicit_request_and_parser_share_one_evidence_contract(desk):
    window = Window(issuer="AMD", period="2025Q4", as_of=date(2026, 2, 4))
    graph = EvidenceGraph(desk.facts, window.as_of)
    for target in TARGETS.values():
        request = Request.bind(window, target)
        assert request.target == target
        if target.disclosure != "comparison":
            continue
        guide, actual = graph.resolve(request)
        for bad in [(guide,), (actual, guide), (guide, replace(actual, period="2024Q4"))]:
            with pytest.raises(ValueError, match="Evidence"):
                calculate(request, bad)
        with pytest.raises(ValueError, match="reference"):
            Request.bind(window, replace(target, reference=None))


@pytest.mark.parametrize("model", [None, propose("compare")], ids=["rules", "forced-comparison"])
def test_interval_comparisons_need_both_dated_disclosures(desk, model):
    for row in timeline():
        issuer, period = row["issuer"], row["period"]
        end = date.fromisoformat(row["result_date"])
        low, high, sales = (Decimal(row[k]) for k in ("low", "high", "sales"))
        position = "within" if low <= sales <= high else "above" if sales > high else "below"
        gap = 0 if position == "within" else min(abs(sales - low), abs(sales - high))
        for question, expected in [
            ("How far was revenue from the guidance range?", gap),
            ("Distance of actual sales from the forecast interval?", gap),
            ("Where did reported revenue land in the guidance range?", sales),
            ("Where were sales relative to the outlook band?", sales),
            ("How far was revenue from the low end of guidance?", abs(sales - low)),
            ("How far was revenue from the upper bound of guidance?", abs(sales - high)),
            ("Actual sales minus the midpoint of the forecast range", sales - (high + low) / 2),
        ]:
            early = ask(desk, model, question, issuer, period, end - timedelta(days=1))
            assert not early.evidence and early.numbers is None and early.position is None
            a = ask(desk, model, question, issuer, period, end)
            assert a.numbers == (expected,) and a.position == position, (question, row, a.note)
            assert [f.filing.accession for f in a.evidence] == [row["guidance"], row["actual"]]


@pytest.mark.parametrize("value", [9299, 9300, 9301, 9600, 9899, 9900, 9901])
def test_closed_interval_and_signed_midpoint_have_distinct_invariants(desk, value):
    r = Request(issuer="AMD", period="2025Q4", as_of=date(2026, 2, 4), tool="compare")
    guidance, actual = EvidenceGraph(desk.facts, r.as_of).resolve(r)
    assert guidance.values == (9300, 9900)
    evidence = (guidance, replace(actual, anchor="$" + format(value, ",")))
    for operation, expected in [
        ("distance", int(value < 9300 or value > 9900)),
        ("default", value - 9600),
        ("midpoint_minus_actual", 9600 - value),
        ("position", value),
        ("from_low", abs(value - 9300)),
        ("from_high", abs(value - 9900)),
    ]:
        request = r.model_copy(update={"operation": operation})
        note, numbers = calculate(request, evidence)
        assert numbers == (expected,)
        assert ("within that range" in note) == (9300 <= value <= 9900)
        assert request.target.required == ("guidance", "actual")

    for operation, lower, upper in [
        ("distance", 9300, 9900),
        ("from_low", 9300, 9300),
        ("from_high", 9900, 9900),
        ("default", 9600, 9600),
    ]:
        gaps = {"above": value - upper, "below": lower - value}
        if operation == "distance":
            gaps["outside"] = max(gaps.values())
        for direction, gap in gaps.items():
            request = r.model_copy(update={"operation": operation, "direction": direction})
            _, numbers = calculate(request, evidence)
            assert numbers == ((gap,) if gap > 0 else None)


def test_directions_require_a_compatible_reference():
    window = Window(issuer="AMD", period="2025Q4", as_of=date(2026, 2, 4))
    for tool, operation, direction in [
        ("actual", "default", "above"),
        ("compare", "midpoint_minus_actual", "below"),
        ("compare", "position", "above"),
        ("compare", "from_high", "outside"),
    ]:
        with pytest.raises(ValueError, match="direction|interval"):
            Request(**window.model_dump(), tool=tool, operation=operation, direction=direction)


def test_annual_amount_never_borrows_a_quarter_from_the_source(desk):
    facts = {f.key: f for f in desk.facts}
    with Path("data/statement_checks.csv").open() as file:
        reports = [row for row in csv.DictReader(file) if row["period"].endswith("Q4")]
    assert len(reports) == 21
    for row in reports:
        f = facts[row["fact"]]
        metric = {"actual": "revenue", "operating": "operating income"}[f.kind]
        year = f.period[:4]
        args = f.filing.issuer, f.period, f.filing.available
        for source in ("Q4 release", "fourth quarter filing", "quarter four earnings release"):
            for q in (
                f"What did the {source} report for FY{year} {metric}?",
                f"Quote FY{year} {metric} from the {source}.",
            ):
                assert normalize_request(q, *args[:2]) is None
                a = ask(desk, propose("search" if q.startswith("Quote") else f.kind), q, *args)
                assert not a.evidence and not a.context and not a.quote and a.numbers is None
        for label in (f"Q4 FY{year}", f"FY{year}Q4", f"4Q{year[2:]}", f"fourth quarter of {year}"):
            assert ask(desk, None, f"Reported {metric} for {label}?", *args).numbers == f.values


def test_quarter_alias_is_binding_for_every_output():
    for row in timeline():
        period = row["period"]
        issuer = row["issuer"]
        n = int(period[-1])
        other = n + 1 if n < 4 else 3
        for metric in (
            "reported revenue",
            "revenue guidance",
            "reported operating income",
            "reported gross margin",
        ):

            def parse(prefix, label, metric=metric, issuer=issuer, period=period):
                question = f"{prefix} the {metric} for {label}."
                return parse_intent(normalize_request(question, issuer, period), issuer)

            level = parse("Give", f"Q{n}")
            quote = parse("Quote", f"quarter {n}")
            assert level.target == quote.target and quote.target.quotable
            assert (level.output, quote.output) == ("number", "quote")
            for label in (
                f"Q{other}",
                f"quarter {other}",
                "quarter " + ("one", "two", "three", "four")[other - 1],
            ):
                assert parse("Quote", label) is None and parse("Give", label) is None


def test_event_is_not_a_subperiod_or_a_replacement_for_actuals(desk):
    for day in (date(2025, 2, 15), date(2025, 4, 18)):
        args = "TSM", "2025Q1", day
        revision = ask(desk, None, "What happened to sales guidance after the earthquake?", *args)
        assert tuple(f.kind for f in revision.evidence) == TARGETS["update", "default"].required
        for metric, value in [("revenue", 25530), ("gross margin", Decimal("58.8"))]:
            for model in [None, propose("update"), propose("search")]:
                for form in ("What was the actual", "Quote the reported"):
                    a = ask(desk, model, f"{form} {metric} after the Taiwan earthquake?", *args)
                    assert not a.evidence and not a.context and a.numbers is None
            answer = ask(desk, None, f"What was actual {metric}?", *args)
            assert answer.numbers == ((value,) if day.month == 4 else None)


@pytest.mark.parametrize(
    "bad",
    [
        "Gaming revenue was $10.3 billion.",
        "US revenue was $10.3 billion.",
        "Revenue in Australia was $10.3 billion.",
        "Revenue was $10.3 billion in Australia.",
        "Revenue increased by $10.3 billion.",
        "Revenue net of royalties was $10.3 billion.",
        "Revenue would have been $10.3 billion.",
    ],
)
def test_same_rounded_amount_is_insufficient_for_a_different_quantity(desk, bad):
    from filing_lens.quotes import amount_spans

    request = Request(issuer="AMD", period="2025Q4", as_of=date(2026, 2, 4), tool="actual")
    (fact,) = EvidenceGraph(desk.facts, request.as_of).resolve(request)
    good = "Revenue increased to $10.3 billion."
    p = Passage(fact.filing, "fixture", "Fourth quarter results", bad + " " + good)
    assert amount_spans(request, fact, [p]) == [(p, good)]
    assert not amount_spans(request, fact, [replace(p, heading="Fourth quarter segment results")])


# Synthetic prose with real dated numeric anchors. The incorrect sentence also
# has the right accession, passage, quarter and, in some cases, rounded amount.
@pytest.mark.parametrize(
    "issuer,period,tool,metric,bad,good",
    [
        (
            "CRM",
            "2026Q3",
            "actual",
            "reported revenue",
            "Subscription and support revenue was $9.7 billion.",
            "Total revenue was $10.3 billion.",
        ),
        (
            "AMZN",
            "2025Q3",
            "operating",
            "reported operating income",
            "Non-operating income was $9.5 billion.",
            "Operating income was $17.4 billion.",
        ),
        (
            "AMD",
            "2025Q4",
            "actual",
            "reported revenue",
            "Revenue was $10.3 million.",
            "Revenue was $10.3 billion.",
        ),
        (
            "AMD",
            "2025Q4",
            "actual",
            "reported sales",
            "Product sales were $10.3 billion.",
            "Sales were $10.3 billion.",
        ),
        (
            "AMD",
            "2025Q4",
            "margin",
            "reported gross margin",
            "Gross margin growth was 54%.",
            "Gross margin was 54%.",
        ),
        (
            "AMD",
            "2025Q4",
            "guidance",
            "revenue guidance range",
            "We expect revenue growth of 10%.",
            "We expect revenue to be $9.6 billion, plus or minus $300 million.",
        ),
    ],
)
def test_selector_only_sees_the_right_sentence(
    monkeypatch, desk, issuer, period, tool, metric, bad, good
):
    f = next(f for f in desk.facts if (f.filing.issuer, f.period, f.kind) == (issuer, period, tool))
    monkeypatch.setattr(desk, "full", True)

    def model(instruction, prompt):
        if "ONE tool" in instruction:
            return '{"tool":"search"}'
        assert bad not in prompt and good in prompt
        return '{"source":1}'

    for text, expected in [(bad, None), (bad + " " + good, good), (good + " " + bad, good)]:
        passage = Passage(f.filing, "same-passage", f"FY{period}", text)
        monkeypatch.setattr(desk, "search", Search([passage]))
        for suffix in ("", " for the quarter", " in the quarter", f" for FY{period}"):
            q = f"Quote the {metric}{suffix}."
            for router in (None, model):
                answer = ask(desk, router, q, issuer, period, f.filing.available)
                assert answer.quote == expected, (answer.note, q)
                assert answer.context == ((passage,) if expected else ())
                assert answer.evidence == ((f,) if expected else ())
                assert not ask(
                    desk, router, q, issuer, period, f.filing.available - timedelta(days=1)
                ).quote


@pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")
def test_real_quotes_retain_the_same_amount_when_wording_changes():
    full = Desk(full=True)
    for issuer, period, metric, amount in [
        ("AMD", "2025Q4", "reported revenue", "$10.3 billion"),
        ("CRM", "2026Q3", "reported revenue", "$10.3 billion"),
        ("NVDA", "2026Q1", "reported revenue", "$44.1 billion"),
        ("AMZN", "2025Q3", "reported operating income", "$17.4 billion"),
        ("TSM", "2025Q1", "reported revenue", "$25.53 billion"),
        ("AMD", "2025Q3", "reported revenue", "$9.2 billion"),
        ("AMD", "2025Q4", "revenue guidance range", "$9.6 billion, plus or minus $300 million"),
    ]:
        day = next(
            f.filing.available
            for f in full.facts
            if (f.filing.issuer, f.period, f.kind) == (issuer, period, "actual")
        )
        for qualifier in ("", " in the quarter", " for the quarter", f" for {period}"):
            a = ask(full, None, f"Quote the {metric}{qualifier}.", issuer, period, day)
            assert amount in (a.quote or "") and a.quote in a.context[0].body, (
                issuer,
                period,
                a.note,
            )
