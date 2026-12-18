from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from filing_lens.agent import ask, route, select_quote
from filing_lens.benchmark import questions
from filing_lens.corpus import Filing, load_facts
from filing_lens.desk import Desk, EvidenceGraph, Request

APRIL = date(2025, 4, 18)
DEMO = Request(issuer="TSM", period="2025Q1", as_of=APRIL, tool="compare")


@pytest.fixture(scope="module")
def desk():
    return Desk()


@pytest.mark.parametrize(
    "case", questions(), ids=lambda c: f"{c.issuer}-{c.period}-{c.tool}-{c.as_of}"
)
def test_reference_values_and_abstentions(case, desk):
    r = Request(issuer=case.issuer, period=case.period, as_of=case.as_of, tool=case.tool)
    a = desk.run(r, case.question)
    assert a.numbers == case.expected
    if a.numbers is None:
        assert not a.evidence
    else:
        assert a.evidence
        for i, f in enumerate(a.evidence, 1):
            assert f.filing.available <= r.as_of
            assert (f.filing.issuer, f.period) == (r.issuer, r.period)
            assert f.key in {p.key for p in a.context}
            assert str(i) in a.note


def test_publication_boundary_and_no_lookahead(desk):
    early = DEMO.model_copy(update={"as_of": date(2025, 4, 17)})
    assert desk.run(early).numbers is None
    later = desk.run(DEMO)
    assert later.numbers == (Decimal("130"),)
    assert "+0.51%" in later.note
    assert "within" in later.note
    assert later.evidence[0].filing != later.evidence[1].filing


def test_dated_graph_distinguishes_tone_from_repricing(desk):
    graph = EvidenceGraph(desk.facts, date(2025, 2, 15))
    edges = graph.edges("TSM", "2025Q1")
    labels = {e[1] for e in edges}
    assert {"refines", "reaffirms"} <= labels
    assert "resolves" not in labels
    original = desk.run(DEMO.model_copy(update={"tool": "guidance", "as_of": date(2025, 2, 15)}))
    assert original.numbers == (25000, 25800)


def test_unresolved_restatement_is_ambiguous(desk):
    duplicate = desk.run(DEMO).evidence[-1]
    assert EvidenceGraph([*desk.facts, duplicate], APRIL).resolve(DEMO) == ()


def test_context_budget_never_drops_a_required_source_silently(desk):
    small = desk.run(DEMO, budget=280)
    assert small.numbers == desk.run(DEMO).numbers
    assert sum(len(p.text) + 2 for p in small.context) <= 280
    assert any("search(" in t for t in small.trace)
    assert desk.run(DEMO, budget=50).numbers is None


@pytest.mark.parametrize(
    "field,bad",
    [
        ("unit", "USD m"),
        ("anchor", "$25.0 billion to $23.1 billion"),
        ("anchor", "-$12 billion to $13 billion"),
        ("anchor", "$7 billion, plus or minus 300"),
    ],
)
def test_malformed_units_and_ranges_fail_closed(field, bad, desk):
    f = desk.run(DEMO).evidence[0]
    with pytest.raises(ValueError):
        _ = replace(f, **{field: bad}).values


def test_wrong_origin_is_rejected_before_fetch():
    fields = load_facts()[0].filing.model_dump()
    fields["url"] = "https://www.sec.gov.other.invalid/foo.htm"
    with pytest.raises(ValidationError):
        Filing(**fields)


def test_lm_cannot_change_the_cutoff_or_add_instructions():
    assert route(lambda *_: '{"tool":"actual","as_of":"2030-01-01"}', "sales") == "unsupported"
    assert route(lambda *_: '{"tool":"delete"}', "sales") == "unsupported"


def test_segment_question_cannot_return_company_sales(desk):
    a = ask(
        desk,
        lambda *_: '{"tool":"actual"}',
        "Find handset sales",
        "QCOM",
        "2025Q4",
        date(2026, 1, 1),
    )
    assert not a.evidence
    assert "scopes disagree" in a.note


def test_only_selected_source_text_can_appear_in_an_extract(desk):
    hit = replace(
        desk.passages[0],
        heading="Fourth quarter FY2024",
        body="Reported sales reflected a weaker product mix.",
    )
    assert hit.body in select_quote(lambda *_: '{"source":1}', "reason", [(hit, hit.body)]).note
    for invalid in [
        "{}",
        '{"source":0}',
        '{"source":2}',
        '{"source":true}',
        '{"source":1,"quote":"made up"}',
    ]:
        assert not select_quote(lambda *_, raw=invalid: raw, "q", [(hit, hit.body)]).context


def test_citation_integrity_survives_mismatched_index():
    desk = Desk()
    actual = desk.run(DEMO).evidence[1]
    desk.locations[actual.key] = desk.facts[0].key
    with pytest.raises(ValueError, match="misattributed"):
        desk.run(DEMO)
