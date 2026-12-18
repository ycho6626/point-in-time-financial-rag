from datetime import date
from pathlib import Path

import pytest

from filing_lens.benchmark import retrieve_study
from filing_lens.corpus import Passage, filings, load_facts
from filing_lens.ingest import parse_html, verified_passages
from filing_lens.retrieve import Search, field_search, period_rank
from filing_lens.tables import attach_captions, table_captions


def test_future_documents_cannot_change_idf_or_top_results():
    early, event, later = filings()[:3]
    docs = [
        Passage(early, "a", "", "revenue revenue growth"),
        Passage(event, "b", "", "margin growth"),
    ]
    cutoff = date(2025, 2, 15)
    small = Search(docs)
    big = Search(docs + [Passage(later, str(i), "", "margin " * 120) for i in range(20)])
    assert small.rank("margin revenue", "TSM", cutoff) == big.rank("margin revenue", "TSM", cutoff)
    assert big.rank("revenue", "TSM", date(2024, 12, 31))["bm25"] == []
    assert not big.rank("revenue", "INTC", cutoff)["bm25"]


def test_period_screen_handles_fiscal_rollover():
    engine = Search([f.passage for f in load_facts()])
    for p in period_rank(engine, "revenue", "NVDA", "2026Q1", date(2026, 3, 1))["period"]:
        assert p.filing.reported in ("2025Q4", "2026Q1")
    assert period_rank(engine, "revenue", "NVDA", "2026Q1", date(2025, 3, 1))["period"]


def test_layout_and_table_cell_boundaries():
    chunks = parse_html(
        filings()[0],
        b"""<html><body>
    <h1>Outlook</h1><h2>Second quarter</h2><p>Guidance details</p>
    <script>ignore this</script>
    <table><tr><th>Metric</th><th>Q2</th></tr>
    <tr><td>Revenue</td><td>$</td><td>100</td></tr>
    <tr><td>Gross margin</td><td>57</td><td>%</td></tr></table></body></html>""",
    )
    assert chunks[1].heading.endswith("Outlook / Second quarter")
    assert "Revenue | $100" in chunks[1].body
    assert "Gross margin | 57%" in chunks[1].body
    assert all("ignore" not in p.text for p in chunks)


def test_field_search_recovers_both_disclosures_and_units_only_after_results():
    # Synthetic HTML on a real filing calendar. More distractors than available slots.
    forecast, _, results = filings()[:3]
    prior = parse_html(
        forecast,
        b"<h2>Outlook</h2><p>We expect revenue between $100 and $110 million.</p>"
        + b"<h2>Highlights</h2><p>Quarterly revenue increased.</p>" * 6,
    )
    current = parse_html(
        results,
        b"""<p>Consolidated Statements of Operations</p>
        <p>(in millions)</p><table><tr><th>Metric</th><th>Q1</th></tr>
        <tr><td>Revenue</td><td>$115</td></tr>
        <tr><td>Operating income</td><td>$20</td></tr></table>""",
    )
    engine = Search(prior + current)
    question = "How far was revenue from the guidance midpoint?"
    early = field_search(engine, question, "TSM", "2025Q1", forecast.available)
    assert early[0] == prior[0] and all(p.filing == forecast for p in early)

    hits = field_search(engine, question, "TSM", "2025Q1", results.available)
    assert len(hits) == 5 and hits[:2] == [prior[0], current[1]]
    assert current[0] not in hits
    row = attach_captions(hits, table_captions(prior + current))[1]
    assert "Revenue | $115" in row.body and "(in millions)" in row.heading


def test_lexical_evaluation_reproduces_card_scores(tmp_path):
    import json

    recorded = json.loads(Path("results/cards.json").read_text())
    assert retrieve_study(False, False, tmp_path)["methods"]["bm25"] == recorded["methods"]["bm25"]


@pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")
def test_all_anchors_are_supported_by_their_original_exhibit():
    passages, locations = verified_passages()
    assert len(locations) == len(load_facts())
    assert len(passages) > len(locations)


def test_snapshot_inputs_are_pinned():
    import hashlib
    import json

    manifest = json.loads(Path("data/manifest.json").read_text())
    for name, expected in manifest["sha256"].items():
        assert hashlib.sha256(Path(name).read_bytes()).hexdigest() == expected


@pytest.mark.skipif(not Path("data/raw").exists(), reason="No downloaded exhibits")
def test_baselines_match_recorded_full_text_results(tmp_path):
    import json

    for transfer, name in [(False, "filings"), (True, "transfer-filings")]:
        recorded = json.loads(Path(f"results/{name}.json").read_text())
        result = retrieve_study(True, False, tmp_path, transfer)
        for method in ("bm25", "period", "rows"):
            assert result["methods"][method] == recorded["methods"][method]
