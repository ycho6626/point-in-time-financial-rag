"""A closed set of research tools. Every result carries its source spans."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Literal

from .contract import TOOLS as TOOLS
from .contract import Request
from .contract import Tool as Tool
from .corpus import NAMES, Fact, Passage, load_facts
from .ingest import verified_passages
from .retrieve import Search, period_rank
from .tables import attach_captions, cell_sources, statement_sources, table_captions


@dataclass(frozen=True)
class Answer:
    note: str
    numbers: tuple[Decimal, ...] | None
    evidence: tuple[Fact, ...]
    trace: tuple[str, ...]
    context: tuple[Passage, ...] = ()
    fetched: tuple[str, ...] = ()
    route: str | None = None
    declined: bool = False
    quote: str | None = None

    @property
    def position(self) -> Literal["above", "within", "below"] | None:
        if tuple(f.kind for f in self.evidence) != ("guidance", "actual"):
            return None
        return range_position(*self.evidence[0].values, self.evidence[1].values[0])


def range_position(
    low: Decimal, high: Decimal, actual: Decimal
) -> Literal["above", "within", "below"]:
    return "above" if actual > high else "below" if actual < low else "within"


class EvidenceGraph:
    """Dated adjacency lists from issuer and period to claims and their filing nodes."""

    def __init__(self, facts: list[Fact], as_of: date):
        self.as_of = as_of
        self.events: dict[tuple[str, str, str], list[Fact]] = defaultdict(list)
        for fact in facts:
            if fact.filing.available <= as_of:
                self.events[fact.filing.issuer, fact.period, fact.kind].append(fact)

    def resolve(self, r: Request) -> tuple[Fact, ...]:
        # An older snapshot cannot establish completeness at a later cutoff.
        if r.as_of > self.as_of:
            return ()
        result = []
        for kind in r.target.required:
            matches = [
                f
                for f in self.events.get((r.issuer, r.period, kind), [])
                if f.filing.available <= r.as_of
            ]
            # Ambiguous amendments require review. Do not select by row order.
            if len(matches) != 1:
                return ()
            result.append(matches[0])
        return tuple(result)

    def edges(self, issuer: str, period: str) -> list[tuple[str, str, str]]:
        edges = []
        target = f"{issuer} FY{period}"
        for (company, quarter, kind), facts in self.events.items():
            if (issuer, period) != (company, quarter):
                continue
            for fact in facts:
                edges.append((target, kind, fact.key))
                edges.append((fact.key, "supported_by", fact.filing.accession))
                linked = {
                    "actual": ("resolves", "guidance"),
                    "margin": ("resolves", "margin_guidance"),
                    "update": ("refines", "guidance"),
                    "reaffirmed": ("reaffirms", "margin_guidance"),
                }.get(kind)
                if linked:
                    relation, prior = linked
                    for earlier in self.events.get((issuer, period, prior), []):
                        if earlier.filing.accepted < fact.filing.accepted:
                            edges.append((fact.key, relation, earlier.key))
        return edges


class Desk:
    def __init__(self, *, full: bool = False, neural: bool = False):
        self.full = full
        self.facts = load_facts()
        if full:
            self.passages, self.locations = verified_passages()
        else:
            self.passages = [f.passage for f in self.facts]
            self.locations = {f.key: f.key for f in self.facts}
        self.search = Search(self.passages, neural)
        # Keep the frozen ranking inputs. Count the attached captions against the
        # live context budget, even when the table is fetched directly by ID.
        self.captions = table_captions(self.passages)
        if full:
            self.passages = attach_captions(self.passages, self.captions)
            statements = statement_sources(self.passages)
            tables = {p.key for p in self.passages if p.is_table}
            self.cells = {
                key: "statement" if p in statements else "cell"
                for key, p in self.locations.items()
                if p in tables
            }
        else:
            self.cells = cell_sources()
            self.passages = [
                replace(p, heading=f"{p.heading} / {f.unit}")
                for p, f in zip(self.passages, self.facts, strict=True)
            ]
        self.by_id = {p.key: p for p in self.passages}

    def run(
        self, r: Request, question: str = "", method: str = "bm25", budget: int = 24000
    ) -> Answer:
        """Select visible sources first. A typed lookup supplies any missing canonical spans."""
        trace = [f"filter({r.issuer}, through {r.as_of})"]
        graph = EvidenceGraph(self.facts, r.as_of)
        evidence = graph.resolve(r)
        trace.append(f"{r.tool}({r.period})")
        if r.operation != "default":
            trace.append(r.operation)
        if not evidence:
            return Answer("Insufficient dated evidence for this request.", None, (), tuple(trace))
        if r.source != "default":
            cell = self.cells.get(evidence[0].key)
            if not cell or (r.source == "statement" and cell != "statement"):
                return Answer("No verified cell of the requested kind.", None, (), tuple(trace))
            trace.append(f"verify {cell} source")
        visible = [
            p
            for p in self.passages
            if p.filing.issuer == r.issuer and p.filing.available <= r.as_of
        ]
        required = list(dict.fromkeys(self.locations[f.key] for f in evidence))
        missing = []
        if sum(len(p.text) + 2 for p in visible) <= budget:
            selected = visible
            trace.append(f"whole context ({len(visible)} passages)")
        else:
            q = question or f"{NAMES[r.issuer]} {r.period} {r.tool} quarterly revenue outlook"
            hits = (
                period_rank(self.search, q, r.issuer, r.period, r.as_of)[method]
                if method in ("period", "rows")
                else self.search.rank(q, r.issuer, r.as_of, (method,))[method]
            )
            trace.append(f"search({method}, top 5) returned {len(hits)}")
            missing = [key for key in required if key not in {p.key for p in hits}]
            if missing:
                trace.append(f"fetch {len(missing)} missing source passages by claim ID")
            selected = []
            for key in dict.fromkeys(required + [p.key for p in hits]):
                passage = self.by_id[key]
                if len(passage.text) + 2 <= budget:
                    selected.append(passage)
                    budget -= len(passage.text) + 2
        if not set(required).issubset({p.key for p in selected}):
            return Answer(
                "The context budget cannot fit all required evidence.", None, (), tuple(trace)
            )
        if any(p.filing.issuer != r.issuer or p.filing.available > r.as_of for p in selected):
            raise ValueError("Ineligible source")
        for fact in evidence:
            passage = self.by_id[self.locations[fact.key]]
            if fact.filing != passage.filing or fact.anchor not in passage.body:
                raise ValueError("Missing or misattributed source span")
        note, numbers = calculate(r, evidence)
        if numbers is None:
            return Answer(note, None, (), tuple(trace + ["direction mismatch"]), declined=True)
        trace.append("verify source IDs, dates and numeric anchors")
        return Answer(
            f"{NAMES[r.issuer]} · FY{r.period}\n{note}",
            numbers,
            evidence,
            tuple(trace),
            tuple(selected),
            tuple(missing),
        )


def fmt(x: Decimal) -> str:
    return f"{x:,.3f}".rstrip("0").rstrip(".")


def calculate(r: Request, facts: tuple[Fact, ...]) -> tuple[str, tuple[Decimal, ...] | None]:
    if not r.accepts(facts):
        raise ValueError("Evidence does not satisfy the financial request")
    values = facts[0].values
    if r.tool == "guidance" and r.operation != "default":
        low, high = values
        label, value = {
            "midpoint": ("midpoint", (low + high) / 2),
            "width": ("width", high - low),
            "low": ("lower bound", low),
            "high": ("upper bound", high),
        }[r.operation]
        return (
            f"The {label} of the USD {fmt(low)}–{fmt(high)} million revenue guidance range "
            f"was USD {fmt(value)} million [1].",
            (value,),
        )
    if r.target.disclosure == "comparison":
        if facts[0].filing.accepted >= facts[1].filing.accepted:
            raise ValueError("Forecast must precede the reported result")
        low, high = values
        (actual,) = facts[1].values
        position = range_position(low, high, actual)
        midpoint = (low + high) / 2
        # Project onto the closed interval, or onto the specific point named by
        # the caller. Check the side before taking an absolute value.
        reference = r.target.reference
        point, label = {
            "interval": (min(max(actual, low), high), "guidance range"),
            "lower": (low, "lower bound"),
            "upper": (high, "upper bound"),
            "midpoint": (midpoint, "guidance midpoint"),
        }[reference]
        delta = actual - point
        side = "above" if delta > 0 else "below" if delta < 0 else "at"
        if reference == "interval":
            side = position
        if r.direction and not (
            side == r.direction or (r.direction == "outside" and side in ("above", "below"))
        ):
            return (
                f"Reported revenue was {side} the {label}. The requested direction does not apply.",
                None,
            )
        note = (
            f"Revenue guidance was USD {fmt(low)}–{fmt(high)} million [1]. "
            f"Reported revenue was USD {fmt(actual)} million [2], {position} that range."
        )
        distance = abs(delta)
        if reference in ("lower", "upper"):
            relation = (
                f"USD {fmt(distance)} million {side} the {label}" if distance else f"at the {label}"
            )
            return f"{note}\nRevenue was {relation} [1, 2].", (distance,)
        if reference == "interval":
            if r.operation == "position":
                return note, (actual,)
            what = {
                "below": "Shortfall below the lower bound",
                "above": "Excess above the upper bound",
                "within": "Distance outside the range",
            }[position]
            return f"{note}\n{what} was USD {fmt(distance)} million [1, 2].", (distance,)

        if r.direction:
            return (
                f"{note}\nRevenue was USD {fmt(distance)} million ({distance / midpoint:.2%}) "
                f"{side} the USD {fmt(midpoint)} million midpoint [1, 2].",
                (distance,),
            )
        reverse = r.operation == "midpoint_minus_actual"
        if reverse:
            delta = -delta
        basis = f"USD {fmt(midpoint)} million midpoint"
        formula = f"The {basis} less actual" if reverse else f"Actual less the {basis}"
        return (
            f"{note}\n{formula} was USD {fmt(delta)} million ({delta / midpoint:+.2%}) [1, 2].",
            (delta,),
        )
    if r.tool == "update":
        if facts[1].values != facts[3].values or any(
            f.filing.accepted >= facts[2].filing.accepted for f in facts[:2]
        ):
            raise ValueError("The update does not corroborate the earlier range")
        bounds = facts[1].values
        return (
            f"Original revenue range of USD {fmt(values[0])}–{fmt(values[1])} million [1]. "
            f"After the earthquake, management leaned toward its lower end [3]. "
            f"Gross margin guidance stayed at {fmt(bounds[0])}–{fmt(bounds[1])}% [2, 4].",
            (*values, *bounds),
        )
    label = {
        "guidance": "Original revenue guidance",
        "actual": "Reported revenue",
        "handsets": "QCT handset revenue",
        "operating": "Reported operating income",
        "margin": "Reported gross margin",
        "margin_guidance": "Gross margin guidance",
    }[r.tool]
    amount = "–".join(fmt(n) for n in values)
    rendered = f"{amount}%" if facts[0].unit == "percent" else f"USD {amount} million"
    return (f"{label} was {rendered} [1].", values)
