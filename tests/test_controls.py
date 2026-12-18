"""Post hoc controls and the scope failures that motivated them."""

import csv
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from filing_lens.agent import ask, normalize_request, rule_route
from filing_lens.benchmark import questions
from filing_lens.controls import field_controls, summarize_controls
from filing_lens.corpus import Fact, Passage, filings, load_facts, previous_period
from filing_lens.desk import TOOLS, Desk
from filing_lens.retrieve import Search
from filing_lens.tables import attach_captions, table_captions
from filing_lens.timeline import baseline_facts

has_html = pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")


def records(name):
    return list(map(json.loads, Path(f"results/{name}.jsonl").read_text().splitlines()))


@pytest.fixture(scope="module")
def desk():
    return Desk()


def test_bad_scope_fails_on_every_route_including_quotations(desk):
    with Path("benchmarks/scope.csv").open() as file:
        cases = list(csv.DictReader(file))
    assert len(cases) == 20
    for c in cases:
        for tool in (*TOOLS, "search", "unsupported", None):

            def force(instruction, data, name=tool):
                return json.dumps({"tool": name}) if "ONE tool" in instruction else '{"source":1}'

            answer = ask(
                desk,
                force if tool else None,
                c["question"],
                c["issuer"],
                c["period"],
                date.fromisoformat(c["as_of"]),
            )
            assert answer.declined and not answer.context and not answer.evidence, (tool, c)
            assert answer.numbers is None and answer.quote is None


@pytest.mark.parametrize("period", ["Q4 FY26", "FY2026Q4", "2026Q4", "fourth quarter 2026"])
def test_matching_quarter_and_currency_are_supported(period, desk):
    answer = ask(
        desk,
        None,
        f"Salesforce {period} revenue in U.S. dollars?",
        "CRM",
        "2026Q4",
        date(2026, 2, 26),
    )
    assert answer.numbers == (Decimal("11201"),)


def test_unrecognized_or_ambiguous_intent_declines():
    assert rule_route("", "AMD") == "unsupported"
    assert rule_route("operating income and sales", "CRM") == "unsupported"
    assert normalize_request("FY2025 guidance", "AMD", "2025Q2") is None


def test_quotation_cannot_substitute_accounting_basis_or_drop_short_qualifier():
    # Both options share the same quarter, filing and numeric anchor.
    desk = Desk()
    desk.full = True
    guide = next(f for f in desk.facts if f.kind == "guidance" and f.filing.issuer == "AMD")
    title = guide.period + " outlook"
    line = f"Revenue is expected to be {guide.anchor}."
    p = Passage(guide.filing, "non-gaap", title, "Non-GAAP " + line)
    q = replace(p, key="eligible", body=line)

    def quote(question, passages):
        desk.search = Search(passages)
        return ask(desk, None, question, "AMD", guide.period, guide.filing.available).quote

    assert not quote("Quote the GAAP revenue outlook", [p])
    assert not quote("Quote the US revenue outlook", [q])
    assert quote("Quote the revenue outlook", [p, q]) == q.body


@pytest.mark.parametrize(
    ("sample", "prefix"), [("questions", ""), ("stress", "stress-"), ("final", "final-")]
)
def test_rule_baseline_replays_without_model_or_html(sample, prefix, desk):
    saved = records(prefix + "rules-filings")
    for c, row in zip(questions(sample), saved, strict=True):
        a = ask(desk, None, c.question, c.issuer, c.period, c.as_of)
        assert a.route == row["predicted"] == c.tool
        assert a.numbers == c.expected and a.quote is None
        assert row["correct"] and row["abstained"] == (c.expected is None)
        assert row["sources"] == [f.key for f in a.evidence]


def test_caption_scope_stops_at_a_new_table_or_exhibit():
    f, g = filings()[:2]
    title = Passage(f, "title", "", "Consolidated Statements of Operations")
    unit = Passage(f, "units", "", "(in millions)")
    first = Passage(f, "a", "", "Revenue | 1,200", ((0, 1, 1, "1,200"),), True)
    second = replace(first, key="b", cells=((0, 2, 1, "1,300"),), body="Sales | 1,300")
    other = replace(first, key="c", cells=((1, 1, 1, "1,200"),))
    passages = [title, unit, first, second, other, unit, replace(first, key="d", filing=g)]
    captions = table_captions(passages)
    assert set(captions) == {"a", "b"}
    for p in attach_captions(passages, captions)[2:4]:
        assert "Statements of Operations" in p.heading and "(in millions)" in p.heading
        assert captions[p.key].source == "units"
        assert p.body in (first.body, second.body)


def test_saved_rerankings_and_swaps_are_auditable_offline():
    rows = records("field-controls")
    assert summarize_controls(rows) == json.loads(Path("results/field-controls.json").read_text())
    sources = {f.accession: f for f in filings()}
    for sample in ("stress", "final"):
        frozen = [r for r in records(f"{sample}-filings") if r["method"] == "field"]
        for r, original in zip((r for r in rows if r["sample"] == sample), frozen, strict=True):
            assert (r["case"], r["gold"], r["full"]) == (
                original["case"],
                original["gold"],
                original["hits"],
            )
            for k in ("short", "indexed"):
                assert len(set(r[k])) == len(r[k]) <= 5
                for key in r[k]:
                    f = sources[key.split(":")[0]]
                    assert f.issuer == r["issuer"] and f.available <= date.fromisoformat(r["as_of"])
            if r["statement"]:
                assert r["statement"] in r["gold"]
                assert r["caption"].split(":")[0] == r["statement"].split(":")[0]
                assert r["scale"] == ("thousands" if r["issuer"] == "LULU" else "millions")


def test_baselines_have_dated_sources_outside_the_retrieval_labels():
    inputs = {f.accession: f for f in filings()}
    facts = {f.key: f for f in load_facts() if f.kind == "actual"}
    with Path("data/baselines.csv").open() as file:
        for c in csv.DictReader(file):
            f = Fact(inputs[c["accession"]], c["period"], "actual", c["unit"], c["anchor"])
            assert f.period == f.filing.reported and f.key not in facts
            facts[f.key] = f
    rows = records("timeline")
    assert len(rows) == 48 and sum(bool(r["seasonal"]) for r in rows) == 21
    for r in rows:
        prior_year = str(int(r["period"][:4]) - 1) + r["period"][4:]
        for kind, period in [
            ("previous", previous_period(r["period"])),
            ("seasonal", prior_year),
            ("lag_five", previous_period(prior_year)),
        ]:
            eligible = [
                f
                for f in facts.values()
                if f.period == period
                and f.filing.issuer == r["issuer"]
                and f.filing.available <= date.fromisoformat(r["forecast_date"])
            ]
            if not eligible:
                assert kind != "previous" and r[kind] is None and r[kind + "_source"] is None
            else:
                (f,) = eligible
                assert r[kind + "_source"] == f.key and r[kind] == str(f.values[0])


@has_html
def test_captions_and_three_supplementary_cells_are_verified():
    desk = Desk(full=True)
    assert len(baseline_facts(desk)) == sum(f.kind == "actual" for f in desk.facts) + 3
    for r in records("field-controls"):
        if r["statement"]:
            p = desk.by_id[r["statement"]]
            caption = desk.captions[p.key]
            assert caption.source == r["caption"] and caption.scale == r["scale"]
            assert r["scale"] in p.heading.lower() and "Statements of Operations" in p.heading


def test_saved_probe_results_match_the_questions():
    for name in ("rules-adversarial", "adversarial", "scope", "rules-scope"):
        with Path("benchmarks", name.removeprefix("rules-") + ".csv").open() as f:
            probes = list(csv.DictReader(f))
        for i, (probe, r) in enumerate(zip(probes, records(name), strict=True), 1):
            expected = "quote" if probe["accession"] else "abstain"
            assert r["case"] == i and r["correct"] and r["expected"] == r["returned"] == expected
            if expected == "quote":
                assert r["source"].split(":")[0] == probe["accession"]
            else:
                assert r["source"] is None


@has_html
def test_field_controls_rebuild_from_exhibits(tmp_path):
    field_controls(tmp_path)
    for suffix in ("json", "jsonl"):
        name = f"field-controls.{suffix}"
        assert (tmp_path / name).read_bytes() == Path("results", name).read_bytes()
