"""Run with uv run --extra demo streamlit run app.py."""

import json
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from filing_lens.agent import ask
from filing_lens.benchmark import questions
from filing_lens.corpus import NAMES, filings
from filing_lens.desk import Desk, EvidenceGraph, Request, calculate, fmt
from filing_lens.periods import fiscal_period
from filing_lens.retrieve import field_search, period_rank

st.set_page_config(page_title="Filing Lens · Evidence desk", page_icon="◩", layout="wide")
st.html("""<style>
.block-container{max-width:1170px;padding-top:3.2rem}
h1,h2,h3 {font-family:Georgia,serif!important;letter-spacing:-.035em!important}
h1 {font-weight:500!important}
[data-testid="stMetricValue"] {font-family:Georgia,serif;font-size:2rem}
.kicker{font:600 12px monospace;color:#00675c;letter-spacing:2px}
.banner{padding:1.25rem 1.5rem;background:#123e40;color:#f9f8ef;border-radius:8px}
.banner .kicker{color:#bddfc8;margin-bottom:.7rem}
.banner .copy{font:normal 1.32rem/1.45 Georgia,serif}
</style>""")


@st.cache_resource
def get_desk(full, neural):
    return Desk(full=full, neural=neural)


LABELS = {
    "compare": "Actual vs. midpoint",
    "guidance": "Revenue guidance",
    "actual": "Reported sales",
    "update": "Earthquake update",
    "margin": "Reported gross margin",
    "operating": "Operating income",
    "margin_guidance": "Margin guidance",
    "handsets": "QCT handsets",
}
READY = all(Path("data/raw", f.accession + ".html").exists() for f in filings())
NEURAL = all(Path("models", m, "model.onnx").exists() for m in ("encoder", "reranker"))
st.html('<div class="kicker">FILING LENS &nbsp; / &nbsp; EARNINGS RESEARCH</div>')
st.title("What had management disclosed?")
st.caption(
    "Replay a disclosure at the start of a UTC day. Each exhibit enters the sample the day after SEC acceptance."
)
desk = get_desk(READY, False)
analysis, search, performance, study, controls = st.tabs(
    ["Research note", "Passage search", "Retrieval study", "Forecast errors", "Model comparison"]
)


def research_note(issuer, period, as_of, tool):
    selected = Request(issuer=issuer, period=period, as_of=as_of, tool=tool)
    answer = desk.run(selected, method="rows")
    st.html(
        f'<div class="banner"><div class="kicker">{issuer} &nbsp; / &nbsp; FY{period} &nbsp; / &nbsp; {as_of}</div><div class="copy">{answer.note.split(chr(10), 1)[-1]}</div></div>'
    )
    if answer.evidence and tool == "compare":
        st.space("small")
        guide, actual = answer.evidence
        mid = sum(guide.values) / 2
        d = actual.values[0] - mid
        a, b, c = st.columns(3)
        a.metric("Guidance midpoint · USD m", fmt(mid))
        b.metric("Revenue · USD m", fmt(actual.values[0]))
        c.metric("Deviation from midpoint", f"{d / mid:+.2%}")
        distance = selected.model_copy(update={"operation": "distance"})
        _, (gap,) = calculate(distance, answer.evidence)
        if gap:
            edge = "low" if answer.position == "below" else "high"
            st.write(
                f"Sales were USD {fmt(gap)} million {answer.position} the {edge} end of guidance."
            )
        if (issuer, period) == ("LULU", "2024Q2"):
            st.caption(
                "The headline rounded sales to USD 2.4 billion. The statement reports sales "
                "in thousands, which reveals the shortfall."
            )
    if answer.evidence:
        st.subheader("Evidence")
        for i, fact in enumerate(answer.evidence, 1):
            p = desk.by_id[desk.locations[fact.key]]
            with st.container(border=True):
                x, y, z = st.columns([3, 2, 1])
                x.markdown(f"**[{i}] {fact.passage.heading.split(' / ')[-1]}**")
                y.text(fact.anchor)
                z.link_button(f"SEC {fact.filing.form} ↗", fact.filing.url)
                st.caption(
                    f"Accepted {fact.filing.accepted:%Y-%m-%d %H:%M UTC}   ·   {p.key}   ·   {fact.unit}"
                )
                if READY:
                    with st.expander("Source passage and heading"):
                        st.text(p.text)
    with st.expander("Trace and evidence graph"):
        st.text("\n".join(answer.trace))
        edges = EvidenceGraph(desk.facts, as_of).edges(issuer, period)
        if edges:
            st.dataframe(
                [dict(Source=x, Relation=y, Target=z) for x, y, z in edges], hide_index=True
            )
    st.caption(
        "These calculations use labeled evidence. Select Retrieval study to see what the search recovered on its own."
    )


with analysis:
    scenario = st.segmented_control(
        "Replay",
        ["Before the miss", "lululemon results", "February update", "April results", "Custom"],
        default="lululemon results",
        selection_mode="single",
        required=True,
    )
    if scenario == "Custom":
        left, middle, right, last = st.columns(4)
        issuer = left.selectbox("Issuer", list(NAMES), format_func=lambda s: NAMES[s])
        periods = sorted({f.period for f in desk.facts if f.filing.issuer == issuer})
        period = middle.selectbox("Fiscal quarter", periods, index=min(1, len(periods) - 1))
        as_of = right.date_input("Available by", date(2026, 3, 18))
        tool = last.selectbox("Question", list(LABELS), format_func=LABELS.get)
    elif scenario in ("Before the miss", "lululemon results"):
        issuer, period, tool = "LULU", "2024Q2", "compare"
        as_of = date(2024, 8, 29 if scenario == "Before the miss" else 30)
    else:
        issuer, period = "TSM", "2025Q1"
        as_of, tool = (
            (date(2025, 2, 15), "update")
            if scenario == "February update"
            else (date(2025, 4, 18), "compare")
        )
    if as_of is None:
        st.info("Select an availability date to replay a disclosure.")
    else:
        research_note(issuer, period, as_of, tool)
with search:
    st.subheader("Search the available exhibits")
    st.caption(
        "Full SEC HTML"
        if READY
        else "Offline labeled excerpts. Run filing-lens fetch to add full exhibits."
    )
    c1, c2, c3 = st.columns(3)
    symbol = c1.selectbox("Company", list(NAMES), index=2)
    cutoff = c2.date_input("Cutoff", date(2025, 9, 1))
    options = (
        ["bm25"]
        + (["dense", "hybrid", "rerank"] if NEURAL else [])
        + (["period", "rows", "field"] if READY else [])
    )
    method = c3.selectbox("Ranking", options)
    target = (
        st.text_input("Target fiscal quarter", "2026Q3")
        if method in ("period", "rows", "field")
        else ""
    )
    query = st.text_input(
        "Question",
        "What did the outlook assume about H20 shipments to China?"
        if READY
        else "FY2026Q3 revenue guidance",
    )
    if cutoff is None:
        st.info("Select a cutoff date to search the exhibits.")
    if (
        query.strip()
        and st.button("Find passages", type="primary", disabled=cutoff is None)
        and cutoff is not None
    ):
        engine = get_desk(READY, method in ("dense", "hybrid", "rerank")).search
        if method in ("period", "rows", "field"):
            try:
                target = fiscal_period(target)
            except ValueError as error:
                st.error(str(error))
                st.stop()
            hits = (
                field_search(engine, query, symbol, target, cutoff)
                if method == "field"
                else period_rank(engine, query, symbol, target, cutoff)[method]
            )
        else:
            hits = engine.rank(query, symbol, cutoff, (method,))[method]
        if not hits:
            st.info("No matching dated passages.")
        for i, hit in enumerate(hits, 1):
            with st.container(border=True):
                st.markdown(
                    f"**{i}. [{hit.key}]({hit.filing.url})** · available {hit.filing.available}"
                )
                st.text(desk.by_id[hit.key].text)
with performance:
    st.subheader("Did the top five include every designated passage?")
    st.caption(
        "Frozen rankings over the full exhibits. A matching ID can still omit a table's unit or date."
    )
    groups = {}
    for title, name in [
        ("Development · 69", "filings"),
        ("Texas Instruments · 12", "transfer-filings"),
        ("Amazon and lululemon · 64", "stress-filings"),
        ("Salesforce · 32", "final-filings"),
    ]:
        metrics = json.loads(Path(f"results/{name}.json").read_text())["methods"]
        groups[title] = {m: 100 * v["complete@5"] / v["n"] for m, v in metrics.items()}
    labels = {
        "bm25": "BM25",
        "period_rerank": "Fiscal reranking",
        "rows": "Row rules",
        "fixed_1": "Fixed pair",
        "field": "Question + field",
    }
    table = pd.DataFrame(groups).loc[list(labels)].rename(index=labels)
    st.bar_chart(
        table,
        stack=False,
        color=["#00675c", "#759f95", "#bb7444", "#2f475e"],
        y_label="All designated passages (%)",
        sort=False,
    )
    st.dataframe(table.round(1))
    st.caption(
        "The fixed pair ignores the question. Both paired methods reserve one slot for the prior outlook, then take reported results where available."
    )
    st.subheader("Did more words help?")
    evidence = json.loads(Path("results/field-controls.json").read_text())
    st.dataframe(
        [
            {
                "Sample": label,
                "Full question": f"{r['full']} / {r['n']}",
                "Metric only": f"{r['metric_only']} / {r['n']}",
                "Full question with captions indexed": f"{r['indexed_captions']} / {r['n']}",
            }
            for label, r in (
                ("Amazon + lululemon", evidence["stress"]),
                ("Salesforce", evidence["final"]),
            )
        ],
        hide_index=True,
    )
    st.caption(
        "The shorter search used only revenue or operating income. Both follow-ups use the same "
        "five slots. All 56 successful searches needing statement rows omitted the separate unit "
        "caption. Live results now carry it alongside each affected row."
    )
    st.subheader("Inspect a Salesforce comparison")
    scores = pd.read_json("results/final-filings.jsonl", lines=True)
    comparisons = scores.query("method == 'field' and tool == 'compare'")
    target = st.selectbox("Salesforce fiscal quarter", list(comparisons.period), index=1)
    row = comparisons[comparisons.period == target].iloc[0]
    extras = pd.read_json("results/duplicates.jsonl", lines=True)
    other = (
        extras[(extras.method == "field") & (extras.case == row["case"])].iloc[0].additional_hits
    )
    st.write(
        "The two designated passages are " + " and ".join(f"`{key}`" for key in row.gold) + "."
    )
    urls = {f.accession: f.url for f in filings()}
    for rank, key in enumerate(row.hits, 1):
        role = (
            "Designated passage"
            if key in row.gold
            else "Equivalent forecast in prose"
            if key in other
            else "Other passage"
        )
        st.markdown(f"{rank}. [{key}]({urls[key.split(':')[0]]}) · {role}")
        if READY:
            with st.expander(f"Read passage {rank}"):
                st.text(desk.by_id[key].text)
    st.caption(
        "The secondary check accepts a prose forecast only if the quarter, fiscal year, revenue guidance and both endpoints occur together. It leaves the primary score unchanged."
    )

with study:
    st.subheader("How good was the original midpoint?")
    expanded = st.checkbox(
        "Include historical sales from comparative columns",
        help="A follow-up check adds 11 earlier sales figures from releases already available "
        "at forecast time. It changes which seasonal comparisons are possible.",
    )
    history = "expanded" if expanded else "timeline"
    dates = pd.read_json(f"results/{history}.jsonl", lines=True)
    names = st.multiselect("Issuers", sorted(dates.issuer.unique()))
    sample = dates[dates.issuer.isin(names)] if names else dates
    x, y, z = st.columns(3)
    x.metric("Below midpoint", f"{(sample.difference < 0).sum()} / {len(sample)}")
    y.metric("Inside original range", f"{(sample.position == 'inside').sum()} / {len(sample)}")
    z.metric("Median days to result", f"{sample.days.median():g}")
    sample = sample.copy()
    sample["Error (%)"] = (100 * sample.difference / sample.mid).round(2)
    sample["Issuer and period"] = sample.issuer + " " + sample.period
    st.bar_chart(sample.set_index("Issuer and period")["Error (%)"], color="#00675c", sort=False)
    st.caption(
        "Signed error is actual sales less the original midpoint, divided by that midpoint. Amounts below are USD millions."
    )
    st.dataframe(
        sample[
            [
                "issuer",
                "period",
                "forecast_date",
                "result_date",
                "low",
                "high",
                "sales",
                "difference",
                "Error (%)",
            ]
        ],
        hide_index=True,
    )
    st.subheader("Which forecasts came closest?")
    st.write(
        "Each row uses only quarters where both forecasts were available at issuance. "
        "Mean absolute percentage error (MAPE) divides the absolute miss by realized sales."
    )
    alternatives = []
    for field, label in [
        ("previous", "Previous quarter"),
        ("seasonal", "Same quarter last year"),
        ("growth_adjusted", "Growth-adjusted seasonal"),
        ("low", "Lower end of guidance"),
        ("high", "Upper end of guidance"),
    ]:
        paired = sample.dropna(subset=[field])
        if paired.empty:
            continue
        mid_error = (paired.mid - paired.sales).abs()
        other_error = (paired[field] - paired.sales).abs()
        alternatives.append(
            {
                "Alternative forecast": label,
                "Quarters": len(paired),
                "Midpoint MAPE": f"{100 * (mid_error / paired.sales).mean():.2f}%",
                "Alternative MAPE": f"{100 * (other_error / paired.sales).mean():.2f}%",
                "Alternative closer": int((other_error < mid_error).sum()),
            }
        )
    st.dataframe(alternatives, hide_index=True)
    st.caption(
        "The endpoints and growth adjustment are post hoc checks. The adjustment applies the "
        "previous quarter’s year-over-year growth rate to sales a year ago. Rows without "
        "matched quarters are omitted. These errors say nothing about stock returns."
    )

with controls:
    st.subheader("Did the language model improve tool selection?")
    st.write(
        "The same rules admitted exactly one correct tool for each of the 177 answerable "
        "requests. That left Qwen no room to improve coverage. Both routes used the same "
        "dated facts and arithmetic. Six more requests preceded disclosure."
    )
    comparison = []
    misses = {}
    for label, name in (("Rules", "rules"), ("Qwen3 1.7B", "local")):
        runs = []
        for prefix, dataset in [("", "questions"), ("stress-", "stress"), ("final-", "final")]:
            run = pd.read_json(f"results/{prefix}{name}-filings.jsonl", lines=True)
            runs.append(run)
            if name == "local":
                cases = questions(dataset)
                for row in run[run.abstained & ~run.should_abstain].itertuples():
                    q = cases[row.case - 1]
                    misses[f"{q.issuer} · {q.period} · {q.question}"] = (q, row)
        suite = pd.concat(runs)
        comparison.append(
            {
                "Router": label,
                "Correct numbers": int((suite.numeric & suite.correct).sum()),
                "Wrong numbers": int((suite.numeric & ~suite.correct).sum()),
                "Missed answers": int((suite.abstained & ~suite.should_abstain).sum()),
                "Correct declines": int((suite.abstained & suite.should_abstain).sum()),
                "Direct lookups": int(suite.fetched.map(bool).sum()),
            }
        )
    st.dataframe(comparison, hide_index=True)
    st.caption(
        "The rules were developed on these question families. Ten Qwen proposals failed "
        "the checks and five selected the unsupported route on answerable requests."
    )
    if misses:
        label = st.selectbox("Inspect an answerable request that Qwen declined", list(misses))
        q, miss = misses[label]
        st.write(
            f"Cutoff {q.as_of} UTC · Qwen selected `{miss.predicted}` · Expected tool `{q.tool}`"
        )
        st.text(ask(desk, None, q.question, q.issuer, q.period, q.as_of).note)
