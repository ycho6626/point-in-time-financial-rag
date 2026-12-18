"""Vary the financial question while keeping the issuer and evidence fixed."""

import csv
import json
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean

import pytest
from pydantic import ValidationError

from filing_lens.agent import ask
from filing_lens.benchmark import adversarial, questions
from filing_lens.corpus import Passage, filings
from filing_lens.desk import TOOLS, Desk, EvidenceGraph, Request
from filing_lens.intent import normalize_request, scope_conflict
from filing_lens.periods import quarter_match, scoped_sentences
from filing_lens.quotes import amount_spans, supports_amount
from filing_lens.timeline import endpoint_diagnostic

has_html = pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")


@pytest.fixture(scope="module")
def desk():
    return Desk()


@pytest.fixture(scope="module")
def full():
    return Desk(full=True)


def records(name):
    return list(map(json.loads, Path(f"results/{name}.jsonl").read_text().splitlines()))


def propose(tool):
    def model(instruction, _):
        return json.dumps({"tool": tool}) if "ONE tool" in instruction else '{"source":1}'

    return model


@pytest.mark.parametrize("use_model", [False, True])
def test_operand_order_and_availability_across_issuers(desk, use_model):
    for row in records("timeline"):
        issuer, period = row["issuer"], row["period"]
        start = date.fromisoformat(row["forecast_date"])
        end = date.fromisoformat(row["result_date"])
        low, high, sales = (Decimal(row[k]) for k in ("low", "high", "sales"))
        mid = (low + high) / 2
        forecast = propose("guidance") if use_model else None
        compare = propose("compare") if use_model else None
        for query, value in [
            ("Midpoint of the original sales range?", mid),
            ("How wide was the revenue outlook range?", high - low),
            ("Lower bound of the revenue forecast?", low),
            ("Upper end of the sales guidance?", high),
        ]:
            assert (
                ask(desk, forecast, query, issuer, period, start - timedelta(days=1)).numbers
                is None
            )
            for day in (start, end):
                answer = ask(desk, forecast, query, issuer, period, day)
                assert answer.numbers == (value,)
                assert [f.kind for f in answer.evidence] == ["guidance"]
        for query, value in [
            ("Actual revenue minus guidance midpoint", sales - mid),
            ("Subtract the forecast midpoint from reported sales", sales - mid),
            ("The middle of the revenue outlook less actuals", mid - sales),
            ("Subtract actual sales from the guidance midpoint", mid - sales),
            ("Guidance midpoint−actual revenue", mid - sales),
            ("Revenue midpoint-actual revenue", mid - sales),
        ]:
            day = end - timedelta(days=1)
            assert not ask(desk, compare, query, issuer, period, day).evidence
            answer = ask(desk, compare, query, issuer, period, end)
            assert answer.numbers == (value,), (issuer, period, query)
            assert f"({value / mid:+.2%})" in answer.note
            assert [f.kind for f in answer.evidence] == ["guidance", "actual"]
        assert not ask(
            desk,
            propose("actual") if use_model else None,
            "Revenue reported at the prior release?",
            issuer,
            period,
            end,
        ).evidence


def test_a_tool_cannot_change_or_supply_missing_operands(desk):
    for question in (
        "Sales or operating income?",
        "Revenue guidance minus actual sales",
        "Revenue midpoint minus actual sales minus the midpoint",
        "Revenue less guidance",
        "Actual revenue minus actual revenue",
        "Revenue less operating income",
        "Give actual revenue and the forecast midpoint",
        "Give revenue and the guidance midpoint",
        "Show the sales and sales outlook",
        "Sales subtract midpoint from actual revenue",
        "What was the midpoint and width of the revenue range?",
        "Actual sales + forecast midpoint",
        "Actual revenue. What was guidance?",
        "How much did the guidance midpoint exceed actual sales?",
        "What was the gap between the guidance midpoint and actual sales?",
        "Gross profit and gross margin?",
        "How much was revenue in the earlier release?",
        "Compare the prior release revenue with the guidance midpoint",
        "How much did QCT revenue less handsets generate?",
        "QCT revenue and handset sales",
        "QCT handset sales minus sales",
        "QCT handset revenue spread",
        "Gross margin in the prior-release?",
        "Width of the gross margin forecast?",
    ):
        for tool in [None, *TOOLS, "search", "unsupported"]:
            answer = ask(
                desk,
                propose(tool) if tool else None,
                question,
                "QCOM",
                "2025Q4",
                date(2025, 11, 15),
            )
            assert not answer.evidence and not answer.context, (question, tool)
            assert answer.numbers is None and answer.quote is None

    for tool, operation in [
        ("compare", "width"),
        ("guidance", "midpoint_minus_actual"),
        ("actual", "midpoint"),
    ]:
        with pytest.raises(ValidationError):
            Request(
                issuer="QCOM",
                period="2025Q4",
                as_of=date(2025, 11, 15),
                tool=tool,
                operation=operation,
            )


def test_reusing_a_later_snapshot_cannot_change_a_historical_answer(desk):
    latest = EvidenceGraph(desk.facts, date.max)
    for row in records("timeline"):
        end = date.fromisoformat(row["result_date"])
        req = Request(issuer=row["issuer"], period=row["period"], as_of=end, tool="compare")
        before = req.model_copy(update={"as_of": end - timedelta(days=1)})
        assert latest.resolve(before) == ()
        assert latest.resolve(req) == EvidenceGraph(desk.facts, end).resolve(req)
        assert not EvidenceGraph(desk.facts, before.as_of).resolve(req)
        _, actual = latest.resolve(req)
        later = actual.filing.model_copy(
            update={"accepted": actual.filing.accepted + timedelta(days=1)}
        )
        amended = EvidenceGraph([replace(actual, filing=later), *desk.facts], date.max)
        assert amended.resolve(req) == latest.resolve(req)
        assert not amended.resolve(req.model_copy(update={"as_of": later.available}))


@pytest.mark.parametrize(
    "label",
    [
        "Q1 FY25",
        "1Q 2025",
        "first-quarter 2025",
        "FY2025Q1",
        "1st quarter",
        "1Q2025",
        "1Q25",
        "Q1'25",
        "Q1FY25",
    ],
)
def test_local_period_can_be_established_by_the_sentence_heading_or_paragraph(label):
    target = "2025Q1"
    assert normalize_request(f"{label} sales", "AMD", target) == "sales"
    assert normalize_request(f"{label} sales", "AMD", "2025Q2") is None
    assert quarter_match(label, "2025Q2") is False
    if "25" in label:
        assert normalize_request(f"{label} sales", "AMD", "2024Q1") is None
        assert quarter_match(label, "2024Q1") is False
    amount = "We expect revenue of $9 billion."
    p = Passage(filings()[0], "example", label, amount)
    assert list(scoped_sentences(p, target)) == [amount]
    assert quarter_match(f"{label} sales were $9 billion compared with $8 billion in 2024.", target)
    text = f"{label} outlook. {amount}\nRevenue is expected to be $32 billion."
    assert amount in list(scoped_sentences(replace(p, heading="Outlook", body=text), target))
    assert not any("$32" in s for s in scoped_sentences(replace(p, heading="", body=text), target))


@pytest.mark.parametrize(
    "conflict",
    [
        "For FY2025",
        "For the full year",
        "Annual outlook",
        "Q2 2025",
        "Q1 FY24",
        "Q1 '24",
        "Q1 and Q2",
        "For the six months ended",
        "For fiscal year 2025",
        "Year-to-date",
        "For the previous quarter",
    ],
)
def test_conflicting_sentence_overrides_quarterly_heading_and_title(conflict):
    p = Passage(
        filings()[0],
        "example",
        "First quarter 2025 outlook",
        f"{conflict}, we expect revenue of $12 billion. Revenue is expected to reach $12 billion.",
    )
    assert not list(scoped_sentences(p, "2025Q1", qualitative_context=True))


def test_reported_amount_needs_local_time_and_rounding_support(desk):
    fact = next(
        f
        for f in desk.facts
        if f.kind == "actual" and f.period == "2025Q4" and f.filing.issuer == "AMD"
    )
    text = "Revenue was $10.3 billion."
    p = Passage(fact.filing, "example", "Results", text)
    assert supports_amount(fact, text)
    assert supports_amount(fact, "Revenue was $10,270 million.")
    for wrong in (
        "$10.300 billion",
        "$10.2 billion",
        "$10.3 million",
        "$34.6 billion",
        "$1,2.3 billion",
    ):
        assert not supports_amount(fact, f"Revenue was {wrong}.")
    req = Request(issuer="AMD", period=fact.period, as_of=fact.filing.available, tool="actual")
    assert not amount_spans(req, fact, [p])
    rival = replace(p, heading="FY2024 Q4", body="Fourth quarter revenue was $10.3 billion.")
    assert not list(scoped_sentences(rival, fact.period))
    q = replace(p, heading="Q4 FY25")
    assert amount_spans(req, fact, [q]) == [(q, text)]


@has_html
def test_each_quarterly_range_survives_changes_in_wording_and_routing(full):
    forecasts = [f for f in full.facts if f.kind == "guidance" and f.filing.issuer == "LULU"]
    assert len(forecasts) == 8
    for f in forecasts:
        for noun in ("guidance", "outlook"):
            question = f"Quote the net revenue {noun} for Q{f.period[-1]} FY{f.period[:4]}?"
            for model in (None, propose("search")):
                answer = ask(full, model, question, "LULU", f.period, f.filing.available)
                assert answer.quote and f.anchor in answer.quote
                assert [p.key for p in answer.context] == [full.locations[f.key]]
                assert not ask(
                    full, model, question, "LULU", f.period, f.filing.available - timedelta(days=1)
                ).quote


@has_html
def test_known_challenges_replay_with_full_text(tmp_path):
    result = adversarial(tmp_path, rules=True, sample="review")
    assert sum(s["correct"] for s in result.values()) == 14
    assert (tmp_path / "rules-review.jsonl").read_bytes() == Path(
        "results/rules-review.jsonl"
    ).read_bytes()


@pytest.mark.parametrize("run", ["rules-review", "review"])
def test_saved_challenges_withhold_unsupported_operations(run):
    with Path("benchmarks/review.csv").open() as stream:
        probes = list(csv.DictReader(stream))
    assert len(probes) == 14
    for probe, row in zip(probes, records(run), strict=True):
        kind = {"decline": "abstain", "quote": "quote"}.get(probe["expected"], "number")
        assert row["expected"] == kind
        if row["returned"] == "number":
            assert kind == "number" and row["evidence"]
            assert list(map(Decimal, row["numbers"])) == [Decimal(probe["expected"])]
        elif row["returned"] == "quote":
            assert kind == "quote" and row["source"] == probe["source"]
        else:
            assert row["returned"] == "abstain"
        assert row["correct"] == (row["returned"] == kind)


def test_router_has_no_room_to_improve_coverage_on_the_original_questions():
    unique = set()
    eligible = blocked = unsupported = 0
    for dataset, prefix in [("questions", ""), ("stress", "stress-"), ("final", "final-")]:
        for case, trial in zip(questions(dataset), records(prefix + "local-filings"), strict=True):
            if case.expected is None:
                continue
            text = normalize_request(case.question, case.issuer, case.period)
            assert text
            allowed = [t for t in (*TOOLS, "search") if not scope_conflict(text, t, case.issuer)]
            assert allowed == [case.tool]
            unique.add((case.tool, text))
            eligible += 1
            if trial["abstained"]:
                blocked += trial["scope_declined"]
                unsupported += trial["predicted"] == "unsupported"
    assert (eligible, len(unique), blocked, unsupported) == (177, 86, 10, 5)


def test_endpoint_and_growth_controls_use_matched_forecasts():
    rows = records("timeline")
    diagnostic = json.loads(Path("results/timeline.json").read_text())["post_hoc"]
    for key, group, wins in [
        ("endpoints", rows, 38),
        ("semiconductors", [r for r in rows if r["sample"] == "questions"], 20),
        ("newer_issuers", [r for r in rows if r["sample"] != "questions"], 18),
    ]:
        errors = [abs(Decimal(r["sales"]) - Decimal(r["high"])) for r in group]
        assert (
            sum(e < abs(Decimal(r["difference"])) for e, r in zip(errors, group, strict=True))
            == wins
        )
        assert diagnostic[key]["high_closer"] == wins
        mape = 100 * mean(e / Decimal(r["sales"]) for e, r in zip(errors, group, strict=True))
        assert diagnostic[key]["high_mape_pct"] == round(float(mape), 3)
    tie = endpoint_diagnostic([dict(low="1", mid="3", high="5", sales="4")])
    assert tie["ties"] == 1 and tie["high_closer"] == 0
    growth = []
    for row in rows:
        if None in (row["seasonal"], row["previous"], row["lag_five"]):
            assert row["growth_adjusted"] is None
            continue
        baseline = Decimal(row["previous"]) * Decimal(row["seasonal"]) / Decimal(row["lag_five"])
        assert Decimal(row["growth_adjusted"]) == baseline
        growth.append(abs(baseline / Decimal(row["sales"]) - 1))
    assert len(growth) == diagnostic["growth_adjusted"]["matched"] == 12
    assert (
        round(float(100 * mean(growth)), 3)
        == diagnostic["growth_adjusted"]["baseline_mape_pct"]
        == 2.062
    )
