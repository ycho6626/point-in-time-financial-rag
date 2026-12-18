"""A deliberately exact, small-corpus search engine. Each query has its own as-of universe."""

import math
import re
from collections import Counter
from datetime import date

import numpy as np

from .corpus import Passage, previous_period
from .models import MiniLM

METHODS = ("bm25", "dense", "hybrid", "rerank")


def terms(text: str) -> list[str]:
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?", text.casefold())


class Search:
    def __init__(self, passages: list[Passage], neural: bool = False):
        self.passages = passages
        self.tokens = [Counter(terms(p.text)) for p in passages]
        self.encoder = MiniLM("encoder") if neural else None
        self.reranker = MiniLM("reranker") if neural else None
        self.vectors = None
        if self.encoder and passages:
            # Each passage is encoded independently. No vocabulary or weights are fit on the sample.
            self.vectors = self.encoder.predict([p.text for p in passages])

    def rank(
        self,
        query: str,
        issuer: str,
        as_of: date,
        methods: tuple[str, ...] = ("bm25",),
        k: int = 5,
        *,
        period: str | None = None,
    ) -> dict[str, list[Passage]]:
        if not set(methods).issubset(METHODS) or k < 1 or not query.strip():
            raise ValueError("Check query, method and k")
        ids = self.eligible(issuer, as_of, period)
        if not ids:
            return {m: [] for m in methods}
        ranks = {}
        bm = self.bm25(query, ids)
        ranks["bm25"] = sorted(
            (i for i in ids if bm[i] > 0), key=lambda i: (-bm[i], self.passages[i].key)
        )
        if any(m != "bm25" for m in methods):
            if not self.encoder or self.vectors is None or not self.reranker:
                raise ValueError("Build Search with neural=True to enable neural methods")
            scores = self.vectors[ids] @ self.encoder.predict([query])[0]
            ranks["dense"] = [ids[i] for i in np.argsort(-scores, kind="stable")]
            fusion: Counter[int] = Counter()
            for ranking in (ranks["bm25"], ranks["dense"]):
                for pos, idx in enumerate(ranking[:40], 1):
                    fusion[idx] += 1 / (60 + pos)
            ranks["hybrid"] = sorted(fusion, key=lambda i: (-fusion[i], self.passages[i].key))
            if "rerank" in methods:
                pool = ranks["hybrid"][:12]
                logits = self.reranker.predict([(query, self.passages[i].text) for i in pool])
                ranks["rerank"] = [pool[i] for i in np.argsort(-logits, kind="stable")]
        return {m: [self.passages[i] for i in ranks[m][:k]] for m in methods}

    def eligible(self, issuer: str, as_of: date, period: str | None) -> list[int]:
        allowed = (period, previous_period(period), None) if period else None
        return [
            i
            for i, p in enumerate(self.passages)
            if p.filing.issuer == issuer
            and p.filing.available <= as_of
            and (allowed is None or p.filing.reported in allowed)
        ]

    def bm25(self, query: str, ids: list[int]) -> dict[int, float]:
        # Even IDF and mean length must not incorporate documents published tomorrow.
        words = set(terms(query))
        df = Counter(w for i in ids for w in words.intersection(self.tokens[i]))
        mean_len = sum(self.tokens[i].total() for i in ids) / len(ids)
        scores = {}
        for i in ids:
            doc = self.tokens[i]
            norm = 1.5 * (0.25 + 0.75 * doc.total() / max(mean_len, 1))
            scores[i] = sum(
                math.log(1 + (len(ids) - df[w] + 0.5) / (df[w] + 0.5))
                * doc[w]
                * 2.5
                / (doc[w] + norm)
                for w in sorted(words.intersection(doc))
            )
        return scores


def period_rank(
    engine: Search, query: str, issuer: str, period: str, as_of: date
) -> dict[str, list[Passage]]:
    """Two diagnostic baselines using filing-level fiscal periods, without answer annotations."""
    previous = previous_period(period)
    # Keep event disclosures as candidates. Their filing does not carry a quarterly results label.
    ids = engine.eligible(issuer, as_of, period)
    scores = engine.bm25(query, ids) if ids else {}

    def ranked(values):
        return [
            engine.passages[i]
            for i in sorted(
                (i for i in ids if values[i] > 0),
                key=lambda i: (-values[i], engine.passages[i].key),
            )[:5]
        ]

    best = max(scores.values(), default=0) or 1
    adjusted = {}
    # An exploratory financial vocabulary and row-structure prior. Query text only.
    q = query.casefold()
    margin = "margin" in q
    handset = "handset" in q
    compare = bool(re.search("midpoint|center of|compare|exceed|beat|miss", q))
    outlook = bool(re.search("forecast|guidance|expect|outlook|project", q))
    for i in ids:
        p = engine.passages[i]
        body = p.body.casefold()
        forecast = p.filing.reported == previous
        if p.filing.reported is None:
            adjusted[i] = scores[i] / best + 2 * ("earthquake" in q and "earthquake" in body)
            continue
        metric = (
            "gross (?:profit )?margin"
            if margin
            else "handsets?"
            if handset
            else "(?:net )?revenues?"
        )
        has_metric = bool(re.search(metric, body))
        # Table rows, prose outlooks and explicit intervals carry different kinds of evidence.
        row = bool(re.search(r"(?:^|\n)(?:gaap )?" + metric + r"(?: \(.+?\))?\s*\|", body))
        band = bool(re.search(r"plus or minus|between .{1,24} and |\d.*(?: to \$| - \$)", body))
        signal = bool(re.search(r"outlook|forecast|expect|guidance", p.text.casefold()))
        target = compare or forecast == outlook
        prior = has_metric + row + (signal + band if forecast else 0)
        adjusted[i] = scores[i] / best + (prior if target and has_metric else 0)
    return {"period": ranked(scores), "rows": ranked(adjusted)}


def paired_search(engine: Search, issuer: str, period: str, as_of: date) -> list[Passage]:
    """For a known revenue comparison task, alternate between outlook and result rows."""
    from itertools import zip_longest

    forecasts, results = split_searches(engine, issuer, period, as_of)
    return [p for pair in zip_longest(forecasts, results) for p in pair if p is not None][:5]


def split_searches(engine: Search, issuer: str, period: str, as_of: date):
    """Question-independent control. Every split gets the same two five-hit searches."""
    prior = previous_period(period)
    forecasts = period_rank(engine, "revenue forecast outlook guidance", issuer, period, as_of)[
        "rows"
    ]
    actuals = period_rank(engine, "reported revenue quarterly results", issuer, period, as_of)[
        "rows"
    ]
    return (
        [p for p in forecasts if p.filing.reported == prior],
        [p for p in actuals if p.filing.reported == period],
    )


def slots(forecasts, results, n):
    return (forecasts[:n] + results + forecasts[n:])[:5]


def field_search(
    engine: Search, question: str, issuer: str, period: str, as_of: date
) -> list[Passage]:
    """Use a statement row and outlook range as structural cues without access to fact labels."""
    q = question.casefold()
    if "margin" in q:
        metric = r"gross (?:profit )?margin"
    elif "handset" in q:
        metric = r"handsets?"
    elif re.search("operating (?:income|profit)|income from operations", q):
        metric = r"operating (?:income|profit)|income from operations"
    elif re.search(r"revenue|sales|top[ -]?line", q):
        metric = r"(?:total )?(?:net )?(?:revenues?|sales)"
    else:
        return period_rank(engine, question, issuer, period, as_of)["period"]

    ids = engine.eligible(issuer, as_of, period)
    if not ids:
        return []
    prior = previous_period(period)

    def side(text, forecast):
        scores = engine.bm25(text, ids)
        best = max(scores.values()) or 1
        for i in ids:
            p = engine.passages[i]
            body = p.body.casefold()
            target = p.filing.reported == (prior if forecast else period)
            if not target or not re.search(rf"\b(?:{metric})\b", body):
                scores[i] = 0
                continue
            if forecast:
                cue = bool(re.search("outlook|forecast|expect|guidance", p.text, re.I))
                structure = bool(
                    re.search(r"plus or minus|between .{1,28} and |\d.*(?: to \$| - \$)", body)
                )
            else:
                cue = p.is_table
                structure = bool(
                    re.search(rf"(?m)^[ |]*(?:gaap )?(?:{metric})(?: \(.+?\))?\s*\|", body)
                )
            scores[i] = 1 + cue + structure + scores[i] / best
        return [
            engine.passages[i]
            for i in sorted(
                (i for i in ids if scores[i]), key=lambda i: (-scores[i], engine.passages[i].key)
            )[:5]
        ]

    forecasts = side(question + " outlook guidance forecast", True)
    actuals = side(question + " reported quarterly results", False)
    return slots(forecasts, actuals, 1)
