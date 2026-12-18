"""Rebuild the two-page brief from saved results. See docs/METHODS.md for the preview."""

import json
from decimal import Decimal
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

PAPER = "#FCFBF7"
INK = "#152F37"
GREEN = "#00675C"
GRAY = "#445F64"
RUST = "#A34A1E"
RULE = "#CFD8D3"
MINT = "#E4F0EB"
W, H = A4
L, R = 43, W - 43
REG, BOLD, DISPLAY = "Helvetica", "Helvetica-Bold", "Times-Roman"
out = Path("output/pdf/filing-lens.pdf")
out.parent.mkdir(parents=True, exist_ok=True)
pdf = Canvas(str(out), pagesize=A4, invariant=True)
pdf.setTitle("Filing Lens | Researching revenue guidance at a historical cutoff")
pdf.setAuthor("Filing Lens")
pdf.setSubject("Point-in-time retrieval, statement reconciliation and forecast evaluation")
pdf.setCreator("Filing Lens research/brief.py")


def text(x, y, s, size=10, font=REG, color=INK, align="left"):
    width = stringWidth(s, font, size)
    left = x - ({"left": 0, "right": 1, "center": 0.5}[align]) * width
    if left < 20 or left + width > W - 20:
        raise ValueError(f"Text exceeds page bounds: {s}")
    pdf.setFillColor(HexColor(color))
    pdf.setFont(font, size)
    pdf.drawString(left, H - y, s)


def line(x, y, end, shade=RULE, weight=0.75):
    pdf.setStrokeColor(HexColor(shade))
    pdf.setLineWidth(weight)
    pdf.line(x, H - y, end, H - y)


def box(x, y, w, h, shade):
    pdf.setFillColor(HexColor(shade))
    pdf.rect(x, H - y - h, w, h, stroke=0, fill=1)


def para(x, y, content, w, size=11, leading=15, color=INK):
    phrase = ""
    for word in content.split():
        trial = (phrase + " " + word).strip()
        if stringWidth(trial, REG, size) > w:
            text(x, y, phrase, size, REG, color)
            y += leading
            phrase = word
        else:
            phrase = trial
    text(x, y, phrase, size, REG, color)
    return y


def page(section, num):
    box(0, 0, W, H, PAPER)
    box(L, 30, 9, 9, GREEN)
    text(L + 15, 39, "FILING LENS", 10.5, BOLD)
    text(R, 39, section.upper(), 9, BOLD, GREEN, "right")
    line(L, 51, R, INK)
    line(L, 789, R)
    text(L, 807, "FILING LENS    /    POINT-IN-TIME RAG    /    PYTHON", 8, BOLD, GRAY)
    text(R, 807, f"{num:02}    /    02", 8.5, BOLD, GRAY, "right")


def link(x, y, label, url):
    width = stringWidth(label, BOLD, 9)
    text(x, y, label, 9, BOLD, GREEN)
    line(x, y + 2, x + width, GREEN, 0.45)
    pdf.linkURL(url, (x, H - y - 3, x + width, H - y + 10), relative=0, thickness=0)


def result(name):
    return json.loads(Path(f"results/{name}.json").read_text())


def forecast_page():
    events = Path("results/timeline.jsonl").read_text().splitlines()
    event = next(
        r for r in map(json.loads, events) if r["issuer"] == "LULU" and r["period"] == "2024Q2"
    )
    sales, low, high = (Decimal(event[k]) for k in ("sales", "low", "high"))
    midpoint = (low + high) / 2
    shortfall = low - sales
    surprise = sales - midpoint

    page("01   /   Forecast evaluation", 1)
    text(L, 96, "A revenue miss hidden by rounding", 32, DISPLAY)
    para(
        L,
        123,
        "lululemon's fiscal Q2 2024 headline put revenue at $2.4 billion, exactly the low end of guidance. "
        f"The income statement reports sales in thousands, revealing a ${shortfall:,.3f} million miss.",
        R - L,
        12.2,
        16,
    )
    box(L, 168, R - L, 162, MINT)
    text(L + 17, 191, "LULULEMON    /    FISCAL Q2 2024", 9.5, BOLD, GREEN)
    text(R - 17, 191, "USD millions", 9.5, REG, GRAY, "right")

    def position(x):
        return L + 76 + float((x - sales) / (high - sales)) * (R - L - 154)

    y = 252
    line(L + 30, y, R - 30, "#A3BDB6", 1.2)
    lo, hi, mid, actual = map(position, [low, high, midpoint, sales])
    line(lo, y, hi, GREEN, 10)
    box(mid - 1.25, y - 9, 2.5, 18, INK)
    pdf.setFillColor(HexColor(RUST))
    pdf.circle(actual, H - y, 5.6, stroke=0, fill=1)
    for x, caption, num, c in [
        (actual, "Reported revenue", f"{sales:,.3f}", RUST),
        (mid, "Guidance midpoint", f"{midpoint:,.0f}", GREEN),
    ]:
        text(x, 217, caption, 10, BOLD, c, "center")
        text(x, 236, num, 15, BOLD, c, "center")
    for x, s in [(lo, f"Low  {low:,.0f}"), (hi, f"High  {high:,.0f}")]:
        text(x, 274, s, 10.5, BOLD, GREEN, "center")
    line(L + 17, 288, R - 17, "#BDD3CB")
    text(L + 17, 312, f"${shortfall:,.3f}m below the range", 12, BOLD, RUST)
    text(
        R - 17,
        312,
        f"${-surprise:,.3f}m below the midpoint ({surprise / midpoint:+.2%})",
        12,
        BOLD,
        INK,
        "right",
    )
    text(L, 364, "What was available on each day?", 19, DISPLAY)
    for y, day, body in [
        (389, "06 JUN 2024", "The original $2.400 to $2.420 billion forecast becomes eligible."),
        (
            411,
            "29 AUG 2024",
            "The comparison tool withholds the result at the start of the UTC day.",
        ),
        (433, "30 AUG 2024", f"The statement becomes eligible. Sales were ${sales:,.3f} million."),
    ]:
        text(L, y, day, 9, BOLD, GREEN)
        text(L + 98, y, body, 10.8)
    para(
        L,
        459,
        "The Python replay covers 58 SEC disclosures from nine issuers. Each enters at the first UTC midnight after SEC acceptance. All 48 comparisons were withheld the day before eligibility and reproduced the next day. An investor may have seen a release earlier.",
        R - L,
        10.2,
        13.4,
        GRAY,
    )
    line(L, 506, R)
    text(L, 535, "Did the midpoint improve on recent sales?", 19, DISPLAY)
    text(
        L,
        556,
        "Mean absolute percentage error against realized revenue, on matching observations",
        10,
        REG,
        GRAY,
    )
    r = result("timeline")
    for i, (label, n, midpoint, baseline, wins) in enumerate(
        [
            (
                "Previous quarter",
                r["matched"],
                r["midpoint_mape_pct"],
                r["last_quarter_mape_pct"],
                r["midpoint_wins"],
            ),
            (
                "Same quarter last year",
                r["seasonal"]["matched"],
                r["seasonal"]["midpoint_mape_pct"],
                r["seasonal"]["last_year_mape_pct"],
                r["seasonal"]["midpoint_wins"],
            ),
        ]
    ):
        y = 606 + i * 25
        if i == 0:
            for x, title in [
                (L, "Forecast to beat"),
                (275, "Pairs"),
                (364, "Midpoint"),
                (449, "Baseline"),
                (R, "Midpoint wins"),
            ]:
                text(x, 582, title.upper(), 8, BOLD, GRAY, "left" if x == L else "right")
            line(L, 589, R)
        text(L, y, label, 10.6)
        for x, s in [
            (275, str(n)),
            (364, f"{midpoint:.2f}%"),
            (449, f"{baseline:.2f}%"),
            (R, f"{wins} / {n}"),
        ]:
            text(x, y, s, 10.6, BOLD if x == 364 else REG, GREEN if x == 364 else INK, "right")
        line(L, y + 8, R)
    upper = r["post_hoc"]["endpoints"]
    growth = r["post_hoc"]["growth_adjusted"]
    expanded = result("expanded")["growth_adjusted"]
    text(
        L,
        662,
        f"The upper end was closer than the midpoint in {upper['high_closer']} of {upper['n']} quarters.",
        11.6,
        BOLD,
        GREEN,
    )
    para(
        L,
        680,
        f"Only {r['below_midpoint']} results fell below the midpoint. A post hoc check put upper-end error at "
        f"{upper['high_mape_pct']:.2f}%. The midpoint beat a growth-adjusted seasonal forecast on average across "
        f"{growth['matched']} originally labeled quarters ({growth['midpoint_mape_pct']:.2f}% vs. {growth['baseline_mape_pct']:.2f}%) "
        f"and {expanded['matched']} with added history ({expanded['midpoint_mape_pct']:.2f}% vs. {expanded['baseline_mape_pct']:.2f}%). "
        "These comparisons cannot establish a trading advantage.",
        R - L,
        10.4,
        13.4,
    )
    text(L, 736, "PRIMARY SOURCES    /    SEC EDGAR", 8.5, BOLD, GRAY)
    link(L, 757, "Q2 outlook in Q1 release", sources[event["guidance"]])
    link(L + 140, 757, "Q2 statement of operations", sources[event["actual"]])
    text(R, 757, "Reproduce in research/replay.ipynb", 9, REG, GRAY, "right")
    pdf.showPage()


def evidence_page():
    page("02   /   Retrieval and validation", 2)
    text(L, 96, "What did the language model add?", 31.5, DISPLAY)
    para(
        L,
        123,
        "Field search found lululemon's revenue row but missed the forecast. In a separate run, Qwen chose the comparison tool. The tool fetched both sources by ID from a graph of 164 dated facts.",
        R - L,
        11.8,
        15.8,
    )
    text(L, 195, "Did the top five include every designated passage?", 17.5, DISPLAY)
    text(
        L,
        215,
        "Both methods use two fiscal BM25 searches and table rules. Direct lookups receive no credit.",
        10,
        REG,
        GRAY,
    )
    box(L, 233, 9, 9, RUST)
    text(L + 15, 241, "Fixed search phrases", 9.5, BOLD, RUST)
    box(L + 156, 233, 9, 9, GREEN)
    text(L + 171, 241, "Question and financial field", 9.5, BOLD, GREEN)
    for j, (group, prefix) in enumerate(
        [
            ("Development", ""),
            ("Texas Instruments", "transfer-"),
            ("Amazon + lululemon", "stress-"),
            ("Salesforce", "final-"),
        ]
    ):
        methods = result(prefix + "filings")["methods"]
        y = 261 + j * 35
        text(L, y + 12, group, 10.5, BOLD)
        for i, (k, c) in enumerate([("fixed_1", RUST), ("field", GREEN)]):
            hits, n = methods[k]["complete@5"], methods[k]["n"]
            x = L + 139
            w = 292
            box(x, y + i * 12, w, 7, "#E1E6E2")
            box(x, y + i * 12, w * hits / n, 7, c)
            text(R, y + 7 + i * 12, f"{hits} / {n}", 9.5, BOLD, c, "right")
    text(
        L,
        415,
        "The fixed pair ignores question wording. Each sample contains a different mix of tasks.",
        9.4,
        REG,
        GRAY,
    )
    line(L, 431, R)
    text(L, 459, "Two checks changed the interpretation", 18.5, DISPLAY)
    para(
        L,
        482,
        "On Salesforce, searching for just revenue or operating income recovered every required passage in 18 of 32 cases, versus 15 with the full question. Swapping questions about revenue within a quarter also erased the advantage of the original wording. Identifying the field explained much of the result.",
        R - L,
        10.9,
        14.3,
    )
    para(
        L,
        544,
        "For Amazon, lululemon and Salesforce, all 56 successful field searches requiring statement rows omitted the separate unit caption. The live desk now attaches it after ranking. A correct passage ID alone cannot establish the scale of a number.",
        R - L,
        10.7,
        14,
        GRAY,
    )
    box(L, 597, R - L, 122, MINT)
    text(L + 15, 617, "TOOL SELECTION    /    183 REQUESTS", 8.7, BOLD, GREEN)

    def totals(router):
        rows = [result(prefix + router + "-filings") for prefix in ("", "stress-", "final-")]
        numeric = sum(r["numeric_answers"] - r["wrong_numeric"] for r in rows)
        missed = sum(r["abstentions"] - r["withheld_correct"] for r in rows)
        lookups = sum(r["direct_lookup_answers"] for r in rows)
        return str(numeric), str(missed), str(lookups)

    for y, label, values in [
        (637, "Router", ("Correct numbers", "Missed answers", "Answers using lookup")),
        (652, "Rules", totals("rules")),
        (667, "Qwen3 1.7B", totals("local")),
    ]:
        text(L + 15, y, label, 9.6, BOLD, GRAY if y == 637 else INK)
        for x, s in zip((287, 415, R - 15), values, strict=True):
            text(x, y, s, 9.6, BOLD if y == 637 else REG, GRAY if y == 637 else INK, "right")
    line(L + 15, 641, R - 15)
    para(
        L + 15,
        688,
        "The rules admitted only the correct tool on all 177 answerable requests, leaving Qwen no room to improve coverage. Both routes withheld the six answers that were unavailable at the cutoff.",
        R - L - 30,
        9.8,
        12.5,
    )
    text(
        L,
        741,
        "SEC XBRL checks found 72 exact matches and one $1m difference within rounding tolerance.",
        9.3,
        BOLD,
        GREEN,
    )
    link(L, 765, "Salesforce forecast table", sources["0001108524-24-000007"])
    link(L + 150, 765, "Qualcomm rounding note", sources["0000804328-25-000084"])
    text(R, 765, "Details in docs/RESULTS.md", 9, REG, GRAY, "right")
    pdf.showPage()


sources = {r["accession"]: r["url"] for r in json.loads(Path("data/filings.json").read_text())}
forecast_page()
evidence_page()
pdf.save()
