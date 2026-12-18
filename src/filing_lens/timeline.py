"""Event-time checks and a descriptive forecast comparison, using dated releases only."""

import csv
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean, median

from .benchmark import questions, write_study
from .corpus import Fact, previous_period
from .desk import Desk, EvidenceGraph, Request
from .history import comparatives, extend_history, growth_forecast
from .ingest import verify_location


def baseline_facts(desk):
    """Use extra statement cells for forecast evaluation only, outside the frozen corpus."""
    facts = [f for f in desk.facts if f.kind == "actual"]
    with Path("data/baselines.csv").open() as file:
        for row in csv.DictReader(file):
            p = desk.by_id[row["passage"]]
            if (row["accession"], row["period"]) != (p.filing.accession, p.filing.reported):
                raise ValueError("Baseline issuer or fiscal quarter differs from the exhibit")
            f = Fact(p.filing, row["period"], "actual", row["unit"], row["anchor"])
            verify_location(f, p, row["locator"])
            expected = {"USD m": "millions", "USD k": "thousands"}[f.unit]
            if desk.captions[p.key].scale != expected:
                raise ValueError("Unexpected baseline unit")
            facts.append(f)
    if len({(f.filing.issuer, f.period) for f in facts}) != len(facts):
        raise ValueError("Ambiguous baseline")
    return facts


def replay(out):
    desk = Desk(full=True)
    history = baseline_facts(desk)
    rows = []
    for dataset in ("questions", "stress", "final"):
        for c in questions(dataset):
            if c.tool != "compare" or c.expected is None:
                continue
            req = Request(issuer=c.issuer, period=c.period, as_of=c.as_of, tool=c.tool)
            guide, actual = EvidenceGraph(desk.facts, c.as_of).resolve(req)
            start, end = guide.filing.available, actual.filing.available
            at_issue = req.model_copy(update={"tool": "guidance", "as_of": start})
            if start >= end or desk.run(at_issue).evidence != (guide,):
                raise ValueError("A unique forecast must precede each outcome")
            yesterday = req.model_copy(update={"as_of": end - timedelta(days=1)})
            today = req.model_copy(update={"as_of": end})
            if desk.run(yesterday, c.question).numbers is not None:
                raise ValueError(f"Premature comparison for {req}")
            answer = desk.run(today, c.question)
            if answer.numbers != c.expected or answer.evidence != (guide, actual):
                raise ValueError(f"Incorrect first eligible result for {req}")
            # The persistence baseline is fixed on the day of the original guidance.
            base = req.model_copy(
                update={"tool": "actual", "period": previous_period(c.period), "as_of": start}
            )
            available = EvidenceGraph(history, start)
            previous = available.resolve(base)
            previous_year = f"{int(c.period[:4]) - 1}{c.period[4:]}"
            seasonal = available.resolve(base.model_copy(update={"period": previous_year}))
            # Project last year's same quarter at the most recent observed YoY growth.
            # All three operands are selected at issue time, including across Q1 rollovers.
            lag_five = available.resolve(
                base.model_copy(update={"period": previous_period(previous_year)})
            )
            lags = {}
            for name, facts in (
                ("previous", previous),
                ("seasonal", seasonal),
                ("lag_five", lag_five),
            ):
                lags[name] = str(facts[0].values[0]) if facts else None
                lags[name + "_source"] = facts[0].key if facts else None
            low, high = guide.values
            mid = (low + high) / 2
            realized = actual.values[0]
            change = realized - mid
            rows.append(
                dict(
                    issuer=c.issuer,
                    sample=dataset,
                    period=c.period,
                    forecast_date=str(start),
                    result_date=str(end),
                    days=(end - start).days,
                    guidance=guide.filing.accession,
                    actual=actual.filing.accession,
                    low=str(low),
                    high=str(high),
                    mid=str(mid),
                    sales=str(realized),
                    **lags,
                    growth_adjusted=growth_forecast(lags),
                    difference=str(change),
                    position="below"
                    if realized < low
                    else "above"
                    if realized > high
                    else "inside",
                    direct_lookup=bool(answer.fetched),
                )
            )
    if len({(r["issuer"], r["period"]) for r in rows}) != len(rows):
        raise ValueError("Duplicate issuer-quarter in timeline")
    expanded = extend_history(rows, comparatives(desk))
    summary = describe(expanded)
    write_study(
        out,
        "expanded",
        expanded,
        {
            "seasonal": summary["seasonal"],
            "growth_adjusted": summary["post_hoc"]["growth_adjusted"],
        },
    )
    return write_study(out, "timeline", rows, describe(rows))


def absolute_errors(key, sample):
    return [abs(Decimal(r[key]) / Decimal(r["sales"]) - 1) for r in sample]


def endpoint_diagnostic(rows):
    """Post hoc sensitivity. Keep the original midpoint for every signed surprise."""
    high = absolute_errors("high", rows)
    mid = absolute_errors("mid", rows)
    return {
        "n": len(rows),
        "low_mape_pct": round(float(100 * mean(absolute_errors("low", rows))), 3),
        "midpoint_mape_pct": round(float(100 * mean(mid)), 3),
        "high_mape_pct": round(float(100 * mean(high)), 3),
        "high_closer": sum(a < b for a, b in zip(high, mid, strict=True)),
        "ties": sum(a == b for a, b in zip(high, mid, strict=True)),
    }


def describe(rows):
    matched = [r for r in rows if r["previous"] is not None]

    midpoint = absolute_errors("mid", matched)
    persistence = absolute_errors("previous", matched)
    yearly = [r for r in rows if r["seasonal"] is not None]
    same_quarter = absolute_errors("seasonal", yearly)
    mid_yearly = absolute_errors("mid", yearly)
    scaled = [r for r in rows if r["growth_adjusted"] is not None]
    mid_scaled = absolute_errors("mid", scaled)
    growth = absolute_errors("growth_adjusted", scaled)
    return dict(
        boundary_pairs=len(rows),
        below_midpoint=sum(Decimal(r["difference"]) < 0 for r in rows),
        interval={
            side: sum(r["position"] == side for r in rows) for side in ("below", "inside", "above")
        },
        median_days=median(r["days"] for r in rows),
        direct_lookups=sum(r["direct_lookup"] for r in rows),
        matched=len(matched),
        seasonal=dict(
            matched=len(yearly),
            midpoint_mape_pct=round(float(100 * mean(mid_yearly)), 3),
            last_year_mape_pct=round(float(100 * mean(same_quarter)), 3),
            midpoint_wins=sum(a < b for a, b in zip(mid_yearly, same_quarter, strict=True)),
        ),
        midpoint_mape_pct=round(float(100 * mean(midpoint)), 3),
        last_quarter_mape_pct=round(float(100 * mean(persistence)), 3),
        midpoint_wins=sum(a < b for a, b in zip(midpoint, persistence, strict=True)),
        post_hoc=dict(
            endpoints=endpoint_diagnostic(rows),
            semiconductors=endpoint_diagnostic([r for r in rows if r["sample"] == "questions"]),
            newer_issuers=endpoint_diagnostic([r for r in rows if r["sample"] != "questions"]),
            growth_adjusted=dict(
                matched=len(scaled),
                midpoint_mape_pct=round(float(100 * mean(mid_scaled)), 3),
                baseline_mape_pct=round(float(100 * mean(growth)), 3),
                midpoint_wins=sum(a < b for a, b in zip(mid_scaled, growth, strict=True)),
            ),
        ),
        by_issuer={
            symbol: dict(
                n=len(group),
                midpoint_mape_pct=round(float(mean(midpoint[i] for i in group) * 100), 3),
                high_mape_pct=endpoint_diagnostic([matched[i] for i in group])["high_mape_pct"],
                last_quarter_mape_pct=round(float(mean(persistence[i] for i in group) * 100), 3),
            )
            for symbol in sorted({r["issuer"] for r in matched})
            if (group := [i for i, r in enumerate(matched) if r["issuer"] == symbol])
        },
    )
