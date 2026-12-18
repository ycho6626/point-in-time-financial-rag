"""Counterexamples from the pre-release review and independent controls."""

import csv
import hashlib
import json
import sys
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from filing_lens.agent import ask, normalize_request, scope_conflict, select_quote
from filing_lens.benchmark import SAMPLES, questions, study_tools, summarize, swap_control
from filing_lens.cli import main
from filing_lens.corpus import Passage, filings, load_facts, previous_period
from filing_lens.desk import TOOLS, Desk, EvidenceGraph, Request
from filing_lens.ingest import parse_html, verify_location
from filing_lens.intent import Commentary
from filing_lens.periods import scoped_sentences
from filing_lens.quotes import commentary_spans
from filing_lens.timeline import describe
from filing_lens.validation import reconcile, select_quarter

has_html = pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")


def read(name):
    return [json.loads(line) for line in Path(f"results/{name}.jsonl").read_text().splitlines()]


@pytest.fixture(scope="module")
def desk():
    return Desk()


@pytest.fixture(scope="module")
def full():
    return Desk(full=True)


def test_unsupported_qualifiers_do_not_silently_disappear(desk):
    with Path("benchmarks/adversarial.csv").open() as file:
        for c in csv.DictReader(file):
            if c["accession"]:
                continue
            for tool in [*TOOLS, "search"]:
                a = ask(
                    desk,
                    lambda *_, name=tool: json.dumps({"tool": name}),
                    c["question"],
                    c["issuer"],
                    c["period"],
                    date.fromisoformat(c["as_of"]),
                )
                assert not a.evidence and not a.context and a.numbers is None, (tool, c)


@pytest.mark.parametrize(
    "text",
    [
        "What was the non‑GAAP gross margin?",
        "What was R&D as a share of sales?",
        "What was gross margin in fiscal 2024?",
        "What was the second quarter FY24 revenue?",
        "How much GAAP net income did AMD report?",
        "What were US sales?",
        "What was the revenue and operating profit?",
        "What was the prior quarter revenue?",
        "Which segment had the best gross margin?",
        "What was the gross margin in euros?",
        "What was NVIDIA sales?",
        "Sales for FY25Q3?",
        "Find Q2 2025 non GAAP sales.",
    ],
)
def test_incompatible_requests_rejected_for_every_numeric_tool(text):
    q = normalize_request(text, "AMD", "2025Q2")
    assert q is None or all(scope_conflict(q, t, "AMD") for t in TOOLS)


def test_scope_check_is_not_a_blanket_refusal(desk):
    for sample in ("questions", "stress", "final"):
        for c in questions(sample):
            result = ask(
                desk,
                lambda *_, tool=c.tool: json.dumps({"tool": tool}),
                c.question,
                c.issuer,
                c.period,
                c.as_of,
            )
            assert result.numbers == c.expected, c


def test_evaluation_scores_actual_search_and_does_not_call_a_quote_an_abstention(
    monkeypatch, tmp_path, desk
):
    from filing_lens import agent
    from filing_lens.benchmark import Case
    from filing_lens.desk import Answer

    c = Case("AMD", "2025Q2", date(2025, 8, 10), "unsupported", "Please quote this", None)
    hit = next(
        p for p in desk.passages if p.filing.issuer == "AMD" and p.filing.reported == "2025Q2"
    )
    monkeypatch.setattr("filing_lens.benchmark.questions", lambda *_: [c])
    monkeypatch.setattr(agent, "LocalModel", lambda: object())
    answer = Answer("excerpt", None, (), (), (hit,), route="search", quote=hit.body)
    monkeypatch.setattr(agent, "ask", lambda *_: answer)
    result = study_tools(False, tmp_path, True)
    assert result["quotations"] == 1 and result["withheld_correct"] == 0 and result["correct"] == 0


def test_synthetic_text_cannot_be_quoted(desk):
    assert all(p.body == f.anchor for p, f in zip(desk.passages, desk.facts, strict=True))
    answer = ask(
        desk,
        lambda *_: '{"tool":"search"}',
        "Quote the sales outlook",
        "AMD",
        "2025Q2",
        date(2025, 8, 10),
    )
    assert not answer.context and not answer.quote
    table = Passage(filings()[0], "key", "", "Revenue | $5,473 | $7,438", is_table=True)
    assert not list(scoped_sentences(table, "2024Q4", qualitative_context=True))


def test_displayed_and_ledger_periods_are_interchangeable(monkeypatch, capsys):
    results = []
    for label in ("2024Q2", "FY2024Q2"):
        monkeypatch.setattr(
            sys, "argv", ["filing-lens", "demo", "--issuer", "LULU", "--period", label]
        )
        main()
        results.append(capsys.readouterr().out)
    assert "2,371.078" in results[0] and results[0] == results[1]
    monkeypatch.setattr(sys, "argv", ["filing-lens", "demo", "--period", "FY2024Q5"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "Use a fiscal quarter" in message and "Traceback" not in message


def test_an_outlook_cannot_quote_the_historical_quarter():
    p = Passage(filings()[0], "key", "", "No H20 sales to Japan in the last quarter.")
    q = replace(
        p,
        key="next",
        heading="First quarter FY2025 outlook",
        body="No H20 sales to Japan in the outlook.",
    )
    text = "quote the outlook on h20 sales to japan"
    topic = Commentary(True, "h20", "sales", "japan")
    spans = commentary_spans(topic, [p, q], "2025Q1", frozenset())
    a = select_quote(lambda *_: '{"source":1}', text, spans)
    assert a.context == (q,) and a.quote == q.body


def test_table_layout_propagates_td_dates_and_preserves_a_blank_quarter():
    html = b"""<div>Outlook</div><p>Expected growth.</p><div>Highlights</div>
    <p>Historical results.</p><table>
    <tr><td></td><td>Q1 2025</td><td colspan="2">Trailing 12 Months</td></tr>
    <tr><td>Consolidated cash flow from operations</td><td>675</td><td>1200</td><td>1000</td></tr>
    <tr><td>Revenue</td><td></td><td>16,049</td><td>16,801</td></tr></table>"""
    passages = parse_html(filings()[0], html, limit=90)
    assert "Outlook" not in passages[1].heading
    assert sum(p.is_table for p in passages) == 2
    assert "Q1 2025" in passages[-1].body
    assert "Revenue |  | 16,049 | 16,801" in passages[-1].body


@has_html
def test_unchanged_exhibit_cannot_substitute_the_prior_year(full):
    f = next(
        f
        for f in full.facts
        if f.filing.issuer == "AMD" and f.period == "2025Q1" and f.kind == "actual"
    )
    p = full.by_id[full.locations[f.key]]
    assert "$5,473" in p.body
    verify_location(f, p, "0/2/3")
    with pytest.raises(ValueError, match="Source location"):
        verify_location(replace(f, anchor="$5,473"), p, "0/2/3")
    later = False
    for p in full.passages:
        if p.filing.issuer != "NVDA":
            continue
        if p.key.endswith(":p0"):
            later = False
        if p.heading.endswith(" / Highlights"):
            later = True
        if later:
            assert "outlook" not in p.heading.lower()
    trailing = next(p for p in full.passages if p.filing.issuer == "TXN" and "$16,049" in p.body)
    assert "Revenue |  | $16,049" in trailing.body
    assert "For 12 Months" in trailing.body


def test_release_boundary_and_signed_errors_across_all_quarters(desk):
    rows = read("timeline")
    assert len(rows) == 48
    for r in rows:
        day = date.fromisoformat(r["result_date"])
        req = Request(issuer=r["issuer"], period=r["period"], tool="compare", as_of=day)
        assert not desk.run(req.model_copy(update={"as_of": day - timedelta(days=1)})).evidence
        result = desk.run(req)
        assert result.numbers == (Decimal(r["difference"]),)
        assert result.evidence[0].filing.available == date.fromisoformat(r["forecast_date"])
        assert result.evidence[1].filing.available == day
        assert Decimal(r["sales"]) - Decimal(r["mid"]) == result.numbers[0]
    assert describe(rows) == json.loads(Path("results/timeline.json").read_text())
    assert sum(r["position"] == "below" for r in rows) == 2


def test_structured_statements_report_rounding():
    result = reconcile()
    assert result["checked"] == 73 and result["exact"] == 72
    assert result["derived_minus_release_usd_m"] == {"0000804328-25-000084:actual": "1"}


def test_statement_export_periods_and_cross_quarter_sources():
    # Check the retained identifiers and dates. Only a refresh can verify source selection.
    facts = {f.key: f for f in load_facts()}
    with Path("data/statement_checks.csv").open() as file:
        rows = list(csv.DictReader(file))
    reports = {}
    for row in rows:
        fact = facts[row["fact"]]
        start, end, filed = (date.fromisoformat(row[k]) for k in ("start", "end", "filed"))
        assert 0 <= (fact.filing.accepted.date() - end).days <= 80
        assert 0 <= (filed - end).days <= 100
        assert row["accession"] != fact.filing.accession
        key = fact.filing.issuer, fact.period
        # Revenue and operating income for one period must identify the same statement.
        source = row["accession"], end
        assert reports.setdefault(key, source) == source
        if fact.period.endswith("Q4"):
            ytd_end = date.fromisoformat(row["nine_months_end"])
            assert 350 <= (end - start).days <= 375
            assert 260 <= (ytd_end - start).days <= 285
            assert 80 <= (end - ytd_end).days <= 100
        else:
            assert 80 <= (end - start).days <= 100
            assert not row["nine_months_accession"] and not row["nine_months_end"]

    matched = 0
    for row in rows:
        fact = facts[row["fact"]]
        if not fact.period.endswith("Q4"):
            continue
        prior = reports.get((fact.filing.issuer, previous_period(fact.period)))
        if prior is not None:
            assert (
                row["nine_months_accession"],
                date.fromisoformat(row["nine_months_end"]),
            ) == prior
            matched += 1
    assert matched == 17


def test_period_end_takes_priority_over_an_inconsistent_year_label():
    fy = dict(
        fy=2025, fp="FY", form="10-K", filed="2026-03-02", start="2025-02-01", end="2026-01-31"
    )
    nine = dict(
        fy=2026, fp="Q3", form="10-Q", filed="2025-12-04", start="2025-02-01", end="2025-10-31"
    )
    stale = {**fy, "start": "2024-02-01", "end": "2025-01-31"}
    day = date(2026, 2, 25)
    assert select_quarter([fy, stale, nine], "2026Q4", day) == [fy, nine]
    with pytest.raises(ValueError, match="Ambiguous"):
        select_quarter([fy, fy, nine], "2026Q4", day)


def test_frozen_rules_and_labels():
    for path in Path("benchmarks").glob("*.sha256"):
        for line in path.read_text().splitlines():
            digest, filename = line.split()
            assert hashlib.sha256(Path(filename).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("sample", SAMPLES)
def test_recompute_coverage_and_dates_from_saved_rankings(sample):
    issuers, dataset, prefix = SAMPLES[sample]
    cases = {
        i: q
        for i, q in enumerate(questions(dataset), 1)
        if q.expected is not None and q.issuer in issuers
    }
    # Rebuild the answer key from the dated operands and the pinned passage ledger.
    # Only the ranked hits themselves must come from the full-text run.
    with Path("data/locations.csv").open() as file:
        locations = {r["fact"]: r["passage"] for r in csv.DictReader(file)}
    graph = EvidenceGraph(load_facts(), max(q.as_of for q in cases.values()))
    references = {}
    for i, q in cases.items():
        request = Request(issuer=q.issuer, period=q.period, as_of=q.as_of, tool=q.tool)
        operands = graph.resolve(request)
        assert request.accepts(operands)
        references[i] = {locations[f.key] for f in operands}

    name = prefix + "filings"
    inputs = {f.accession: f for f in filings()}
    data = read(name)
    expected = json.loads(Path(f"results/{name}.json").read_text())
    assert len(expected["methods"]) == 12
    assert Counter((r["case"], r["method"]) for r in data) == Counter(
        (i, method) for i in cases for method in expected["methods"]
    )
    for r in data:
        q = cases[r["case"]]
        assert (r["issuer"], r["period"], r["as_of"], r["tool"]) == (
            q.issuer,
            q.period,
            str(q.as_of),
            q.tool,
        )
        gold, hits = references[r["case"]], r["hits"]
        assert r["gold"] == sorted(gold)
        assert len(set(hits)) == len(hits) <= 5
        assert r["complete"] == gold.issubset(hits)
        assert r["recall"] == len(gold.intersection(hits)) / len(gold)
        assert r["first"] == bool(gold.intersection(hits[:1]))
        assert r["violations"] == 0
        for key in hits + r["gold"]:
            source = inputs[key.split(":")[0]]
            assert source.issuer == q.issuer and source.available <= q.as_of
    assert summarize(data)["methods"] == expected["methods"]
    if "swap_control" in expected:
        scores = swap_control(data)
        assert scores == expected["swap_control"]
        for variant in range(1, 5):
            method = f"fixed_{variant}"
            assert scores[method]["complete"] == 3 * expected["methods"][method]["complete@5"]


@has_html
def test_evidence_selection_with_forced_search_route(tmp_path):
    from filing_lens.benchmark import adversarial

    # The selector always takes the first offered clause. Test what it can actually see.
    def first(instruction, data):
        return '{"tool":"search"}' if "ONE tool" in instruction else '{"source":1}'

    scores = adversarial(tmp_path, first)
    assert scores["abstain"] == {"n": 22, "correct": 22, "wrong_answers": 0}
    assert scores["quote"] == {"n": 6, "correct": 6, "wrong_answers": 0}


@pytest.mark.parametrize("prefix", ["", "stress-", "final-"])
def test_live_answer_summary_matches_recorded_decisions(prefix):
    name = prefix + "local-filings"
    rows = read(name)
    totals = json.loads(Path(f"results/{name}.json").read_text())
    assert len(rows) == totals["n"]
    assert sum(row["numeric"] for row in rows) == totals["numeric_answers"]
    assert sum(row["abstained"] for row in rows) == totals["abstentions"]
    assert sum(bool(row["fetched"]) for row in rows) == totals["direct_lookup_answers"]
    assert sum(row["numeric"] and not row["correct"] for row in rows) == totals["wrong_numeric"]
    assert all(not (row["quote"] and row["abstained"]) for row in rows)
