"""Exercise the same financial roles across dates, sources, word orders and tools."""

import csv
import json
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from filing_lens.agent import ask
from filing_lens.contract import Request
from filing_lens.corpus import Passage, filings, previous_period
from filing_lens.desk import Desk
from filing_lens.intent import Commentary, normalize_request, parse_intent
from filing_lens.quotes import amount_spans, commentary_spans
from filing_lens.tables import cell_sources, statement_sources


@pytest.fixture(scope="module")
def desk():
    return Desk()


def replay():
    for line in Path("results/timeline.jsonl").read_text().splitlines():
        row = json.loads(line)
        start = date.fromisoformat(row["forecast_date"])
        end = date.fromisoformat(row["result_date"])
        yield row, (row["issuer"], row["period"]), start, end


def propose(tool):
    return lambda *_: json.dumps({"tool": tool})


def withheld(answer):
    assert answer.numbers is None and answer.quote is None, answer.note
    assert not answer.context and not answer.evidence


def test_reporting_quarter_cannot_date_a_source(desk):
    for row, scope, start, end in replay():
        period = row["period"]
        quarter = f"{period[-2:]} FY{period[:4]}"
        forecast = ask(desk, None, f"What was the sales outlook for {quarter}?", *scope, start)
        assert forecast.numbers == (Decimal(row["low"]), Decimal(row["high"]))
        assert forecast.evidence[0].filing.reported == previous_period(period)
        for source in ("release", "filing", "report"):
            for label in (f"{source} for {quarter}", f"{quarter} {source}"):
                for question in (
                    f"In the {label}, what was the sales outlook?",
                    f"What was the revenue guidance in the {label}?",
                    f"Quote the revenue guidance in the {label}.",
                ):
                    for day in (start, end):
                        answer = ask(desk, None, question, *scope, day)
                        withheld(answer)
                        assert answer.declined  # Decline before looking for an exhibit.


def test_a_realized_comparison_needs_both_filings(desk):
    for row, scope, start, end in replay():
        low, high, sales = (Decimal(row[key]) for key in ("low", "high", "sales"))
        mid = (low + high) / 2
        assert ask(desk, None, "Midpoint of sales guidance?", *scope, start).numbers == (mid,)
        for question, value in (
            ("Was revenue in line with the forecast?", sales),
            ("Was revenue at the midpoint of guidance?", sales - mid),
            ("Was revenue at the low end of guidance?", abs(sales - low)),
            ("Did the company generate revenue at the low end of guidance?", abs(sales - low)),
            ("How far from the bottom of the sales outlook was revenue?", abs(sales - low)),
            ("How far was revenue from the guidance midpoint?", sales - mid),
            ("Did revenue beat or miss the guidance midpoint?", sales - mid),
            ("Was revenue above or below the guidance midpoint?", sales - mid),
            ("The guidance midpoint minus actual revenue", mid - sales),
        ):
            for day in (start, end - timedelta(days=1)):
                withheld(ask(desk, None, question, *scope, day))
            answer = ask(desk, None, question, *scope, end)
            assert answer.numbers == (value,), (scope, question, answer.note)
            assert [f.filing.accession for f in answer.evidence] == [row["guidance"], row["actual"]]
            assert answer.position == (
                "below" if sales < low else "above" if sales > high else "within"
            )
        for day in (start, end):
            for question in (
                "What was the difference between actual revenue and guidance?",
                "How far was sales from the forecast?",
                "How far was revenue below the preferred end of guidance?",
            ):
                withheld(ask(desk, None, question, *scope, day))


@pytest.mark.parametrize("model", [None, propose("compare")], ids=["rules", "forced-comparison"])
def test_both_directions_against_every_reference(desk, model):
    # Ask both sides independently of the outcome, even if sales were inside the range.
    for row, scope, _, end in replay():
        low, high, sales = (Decimal(row[key]) for key in ("low", "high", "sales"))
        mid = (low + high) / 2
        for reference, lower, upper in (
            ("the guidance range", low, high),
            ("the guidance midpoint", mid, mid),
            ("the low end of guidance", low, low),
            ("the top end of guidance", high, high),
        ):
            excess, shortfall = sales - upper, lower - sales
            questions = [
                (f"How far was revenue below {reference}?", shortfall),
                (f"How far was revenue above {reference}?", excess),
                (f"By how much did revenue miss {reference}?", shortfall),
                (f"How much did sales fall short of {reference}?", shortfall),
                (f"How much did revenue exceed {reference}?", excess),
                (f"Did sales beat {reference} and by how much?", excess),
                (f"Did revenue clear {reference}?", excess),
                (f"How far under {reference} were sales?", shortfall),
                (f"How far was {reference} over reported sales?", shortfall),
                (f"How far above actual revenue was {reference}?", shortfall),
                (f"How far below reported revenue was {reference}?", excess),
                (f"How far above {reference} was reported sales?", excess),
            ]
            if reference == "the guidance range":
                questions.extend(
                    [
                        (f"How far was revenue outside {reference}?", max(excess, shortfall)),
                        ("Did revenue beat guidance?", excess),
                        ("Did the company miss its sales forecast?", shortfall),
                    ]
                )
            for question, gap in questions:
                early = ask(desk, model, question, *scope, end - timedelta(days=1))
                withheld(early)
                assert early.position is None and "direction" not in early.note
                answer = ask(desk, model, question, *scope, end)
                if gap > 0:
                    assert answer.numbers == (gap,), (scope, question, answer.note)
                    assert [f.filing.accession for f in answer.evidence] == [
                        row["guidance"],
                        row["actual"],
                    ]
                else:
                    withheld(answer)
                    assert answer.declined and "direction" in answer.note, (
                        scope,
                        question,
                        answer.note,
                    )


def test_shortfall_is_a_magnitude_and_subtraction_is_signed(desk):
    scope = "LULU", "2024Q2", date(2024, 8, 30)
    for question in (
        "How far was revenue below the midpoint?",
        "How much did sales miss the midpoint?",
    ):
        assert ask(desk, None, question, *scope).numbers == (Decimal("38.922"),)
    signed = ask(desk, None, "Actual revenue minus guidance midpoint", *scope)
    assert signed.numbers == (Decimal("-38.922"),)
    for question in (
        "How much did sales exceed the midpoint?",
        "How far was revenue above the guidance range?",
    ):
        withheld(ask(desk, None, question, *scope))


def test_changes_are_distinct_from_levels_across_measures(desk):
    names = {
        "actual": "revenue",
        "margin": "gross margin",
        "operating": "operating income",
        "handsets": "QCT handset revenue",
    }
    facts = {(f.filing.issuer, f.period, f.kind): f for f in desk.facts if f.kind in names}
    falling = Counter()
    for (issuer, period, kind), current in facts.items():
        last = facts.get((issuer, previous_period(period), kind))
        if last is None or last.values[0] <= current.values[0]:
            continue
        falling[kind] += 1
        scope = (issuer, period, current.filing.available)
        metric = names[kind]
        assert ask(desk, None, f"What was {metric}?", *scope).numbers == current.values
        for question in (
            f"How much did {metric} fall?",
            f"By how much did {metric} fall in the quarter?",
            f"Quote how much {metric} fell.",
        ):
            withheld(ask(desk, None, question, *scope))
            tool = "search" if question.startswith("Quote") else kind
            withheld(ask(desk, propose(tool), question, *scope))
    assert falling == {"actual": 9, "margin": 8, "handsets": 2, "operating": 9}


@pytest.mark.parametrize(
    "modifier", ["per share", "after tax", "at constant currency", "prior year"]
)
def test_every_part_of_a_question_must_be_consumed(modifier):
    def parse(text):
        return parse_intent(normalize_request(text, "LULU", "2024Q2"), "LULU")

    for request in (
        "What was the reported revenue",
        "Quote the Q2 FY2024 sales outlook",
        "How far above sales was the forecast midpoint",
        "What was the difference between sales and the guidance midpoint",
    ):
        assert parse(request)
        words = request.split()
        for index in range(len(words) + 1):
            changed = " ".join([*words[:index], modifier, *words[index:]])
            assert parse(changed) is None, changed


def test_a_model_can_neither_remove_nor_invent_a_reference(desk):
    scope = ("LULU", "2024Q2", date(2024, 8, 30))
    for tool in ("guidance", "actual", "search", "compare"):
        model = propose(tool)
        for question in (
            "Actuals minus the midpoint of guidance",
            "What was the difference between actual revenue and guidance?",
            "Quote the revenue guidance in the release for Q2 FY2024.",
            "What revenue did management give?",
        ):
            withheld(ask(desk, model, question, *scope))
        query = "How far above actual revenue was the guidance midpoint?"
        answer = ask(desk, model, query, *scope)
        if tool == "compare":
            assert answer.numbers == (Decimal("38.922"),)
        else:
            withheld(answer)


def check_sources(desk):
    amd = ("AMD", "2025Q2", date(2025, 8, 6))
    lulu = ("LULU", "2024Q2", date(2024, 8, 30))
    tsm = ("TSM", "2025Q1", date(2025, 4, 18))
    # The labeled AMD cell is in a summary. TSM's USD figure is prose only.
    assert ask(desk, None, "What was the precise revenue?", *amd).numbers == (7685,)
    withheld(ask(desk, None, "What was the precise revenue?", *tsm))
    question = "What was the precise revenue from the income statement?"
    withheld(ask(desk, None, question, *amd))
    assert ask(desk, None, question, *lulu).numbers == (Decimal("2371.078"),)
    for scope in (amd, lulu, tsm):
        for text in (
            "Quote the precise revenue from the income statement.",
            "Quote the revenue from the statement of operations.",
            "Quote the exact sales.",
            "Quote the reported revenue in millions.",
        ):
            for model in (None, propose("search")):
                answer = ask(desk, model, text, *scope)
                withheld(answer)
                assert answer.declined


def test_offline_cell_constraints(desk):
    check_sources(desk)
    with pytest.raises(ValidationError):
        Request(
            issuer="AMD",
            period="2025Q2",
            as_of=date(2025, 8, 6),
            tool="compare",
            source="statement",
        )


@pytest.mark.parametrize("activity", ["sales", "shipments"])
@pytest.mark.parametrize("region", ["Japan", "Canada", "China"])
def test_an_unrelated_destination_in_the_same_sentence_is_ineligible(activity, region):
    text = f"Quote the results on X900 {activity} to {region}."
    topic = parse_intent(normalize_request(text, "AMD", "2025Q1"), "AMD")
    assert topic == Commentary(False, "x900", activity, region.lower())
    proper = f"There were no X900 {activity} to {region} in the quarter."
    other = (
        f"X900 {activity} to a customer outside of {region} reached $45 million.",
        f"X900 {activity} to France exceeded Z20 {activity} to {region}.",
        f"X900 {activity} from {region} reached $45 million.",
        f"X900 {activity} to {region}-based suppliers were flat.",
    )
    passage = Passage(filings()[0], "text", "Q1 FY2025 results", " ".join((*other, proper)))
    spans = commentary_spans(topic, [passage], "2025Q1", frozenset())
    assert spans == [(passage, proper)]


def test_a_decimal_inside_a_segment_sentence_preserves_its_scope():
    topic = Commentary(False, "x900", "headwinds")
    line = (
        "Data Center segment revenue was $1.5 billion despite headwinds impacting X900 shipments."
    )
    unrelated = (
        "Gaming segment revenue was $1.5 billion despite headwinds impacting X900 shipments."
    )
    p = Passage(filings()[0], "segment", "Q1 FY2025 results", unrelated + " " + line)
    assert commentary_spans(topic, [p], "2025Q1", frozenset()) == [(p, line)]


@pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")
def test_full_source_constraints_and_offline_ledger_agree():
    desk = Desk(full=True)
    check_sources(desk)
    labeled = set(desk.locations.values())
    headings = statement_sources(desk.passages)
    with Path("data/statement_sources.csv").open() as file:
        ledger = {row["passage"]: row["heading"] for row in csv.DictReader(file)}
    assert ledger == {key: heading for key, heading in headings.items() if key in labeled}
    assert desk.cells == cell_sources()

    scope = ("AMD", "2025Q2", date(2025, 8, 6))
    prose = ask(desk, None, "Quote the reported revenue.", *scope)
    assert prose.quote and "$7.7 billion" in prose.quote
    for source in ("statement", "cell"):
        r = Request(issuer=scope[0], period=scope[1], as_of=scope[2], tool="actual", source=source)
        assert not amount_spans(r, prose.evidence[0], list(prose.context))

    nvda = ("NVDA", "2026Q2", date(2025, 8, 28))

    def choose_second(instruction, payload):
        if "ONE tool" in instruction:
            return '{"tool":"search"}'
        assert "outside of China" not in payload
        return '{"source":2}'

    for country in ("China", "China-based customers"):
        for prompt in ("Quote the results on", "Quote what results included from"):
            query = f"{prompt} H20 sales to {country}."
            answer = ask(desk, None, query, *nvda)
            assert "no H20 sales to China-based customers" in answer.quote
            withheld(ask(desk, choose_second, query, *nvda))
    withheld(ask(desk, None, "Quote what results included from H20 sales.", *nvda))
