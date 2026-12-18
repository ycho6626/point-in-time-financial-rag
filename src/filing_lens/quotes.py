"""Select evidence for the requested quantity before a model sees candidate sentences."""

import re
from decimal import Decimal

from .contract import TARGETS, Request
from .corpus import NAMES, Fact, Passage
from .intent import NON_GAAP, Commentary
from .periods import normalize_labels, remove_matching_labels, scoped_sentences

_FORWARD = re.compile(r"\b(outlook|guidance|forecast|projected|expects?|expected)\b", re.I)
_SUBJECT = {
    "revenue": re.compile(r"\b(?:revenues?|sales)\b", re.I),
    "operating_income": re.compile(
        r"\b(?:operating (?:profit|income)|income from operations)\b", re.I
    ),
    "gross_margin": re.compile(r"\bgross (?:profit )?margin\b", re.I),
    "handset_revenue": re.compile(r"\bhandsets? (?:sales|revenue)\b", re.I),
}
_QUERY = {
    "revenue": "revenue sales",
    "operating_income": "operating income",
    "gross_margin": "gross margin",
    "handset_revenue": "handset revenue",
}
_MONEY = re.compile(r"\$((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(billion|million|[bm])\b", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
# A matching number alone does not identify a financial measure. Only allow
# known modifiers of a consolidated level and a direct grammatical link to it.
_MODIFIERS = frozenset(
    """
a the we company reports reported expects expect outlook is for gaap quarterly
consolidated net total record in
""".split()
)
_LEVEL = re.compile(
    r"(?:(?:was|were|is|of|totaled|reached|at|(?:rose|fell|increased|decreased|grew) to) )?"
    r"(?:(?:a )?record )?(?:approximately )?",
    re.I,
)
_OUTLOOK = re.compile(
    r"(?:(?:(?:is|are) expected )?to be |(?:is|of) )?"
    r"(?:(?:in the range of|between|approximately) )?",
    re.I,
)
_COMPONENT = re.compile(
    r"\b(?:segment|subscription|services|division|product|international|domestic|handsets?|"
    r"data center|wafer|shipments?|regional|license|hardware|software|cloud|advertising)\b",
    re.I,
)


def supported_subject(fact: Fact, prefix: str) -> bool:
    """Unknown subject modifiers may describe a geography or business line."""
    prefix = re.sub(r"['’]s\b", "", prefix.lower())
    prefix = re.sub(r"\bin us dollars\b", "", prefix)
    prefix = remove_matching_labels(prefix, fact.period)
    if prefix is None:
        return False
    issuer = fact.filing.issuer
    names = [issuer.lower(), NAMES[issuer].lower()]
    if issuer == "TXN":
        names.append("ti")
    for name in names:
        prefix = re.sub(rf"\b{re.escape(name)}\b", " ", prefix)
    if fact.kind == "handsets":
        prefix = re.sub(r"\bqct\b", " ", prefix)
    return set(re.findall(r"\w+", prefix)) <= _MODIFIERS


def complete_level(suffix: str) -> bool:
    """Allow a trailing reporting quarter but no unparsed qualifier on the amount."""
    clause = re.split(r"[,.;]|\band\b", suffix, maxsplit=1, flags=re.I)[0].strip()
    return not clause or bool(
        re.fullmatch(
            r"(?:in|for|during) (?:the )?(?:q[1-4]|quarter)(?: (?:of )?(?:fy)?\d{2,4})?",
            normalize_labels(clause),
        )
    )


def amount_query(request: Request) -> str:
    ordinal = ("first", "second", "third", "fourth")[int(request.period[-1]) - 1]
    suffix = " outlook guidance expects" if request.target.disclosure == "forecast" else ""
    return f"{ordinal} quarter {_QUERY[request.target.metric]}{suffix}"


def rounded_match(expected: Decimal, printed: str, scale: int) -> bool:
    amount = Decimal(printed.replace(",", ""))
    resolution = Decimal(1).scaleb(amount.as_tuple().exponent) * scale
    return abs(expected - amount * scale) <= resolution / 2


def supports_amount(fact: Fact, line: str) -> bool:
    """Bind the first amount after the requested subject to the dated fact, including scale."""
    target = TARGETS[fact.kind, "default"]
    if not target.quotable or NON_GAAP.search(line):
        return False
    subject = _SUBJECT[target.metric].search(line)
    if not subject:
        return False
    if target.metric != "handset_revenue" and _COMPONENT.search(line):
        return False
    # Releases can list several measures in the same sentence. Keep only the
    # immediate clause when an earlier figure ends at a comma.
    prefix = re.split(r"(?:billion|million|%)\s*,", line[: subject.start()], flags=re.I)[-1]
    if not supported_subject(fact, prefix):
        return False
    tail = line[subject.end() :].lstrip()
    if target.disclosure == "forecast":
        # The whole range, including any tolerance or unit, must appear together.
        lead, anchor, suffix = tail.partition(fact.anchor)
        return bool(anchor and _OUTLOOK.fullmatch(lead) and complete_level(suffix))
    amount = (_PERCENT if fact.unit == "percent" else _MONEY).search(tail)
    if (
        not amount
        or not _LEVEL.fullmatch(tail[: amount.start()])
        or not complete_level(tail[amount.end() :])
    ):
        return False
    scale = 1000 if fact.unit != "percent" and amount[2].lower().startswith("b") else 1
    return rounded_match(fact.values[0], amount[1], scale)


def amount_spans(request: Request, fact: Fact, hits: list[Passage]) -> list[tuple[Passage, str]]:
    """A direct quotation must satisfy the same request as a numeric lookup."""
    if request.source != "default" or not request.target.quotable or not request.accepts((fact,)):
        return []
    forecast = request.target.disclosure == "forecast"
    return [
        (p, line)
        for p in hits
        if p.filing == fact.filing
        and not NON_GAAP.search(p.heading)
        and (request.target.metric == "handset_revenue" or not _COMPONENT.search(p.heading))
        for line in scoped_sentences(p, request.period)
        if bool(_FORWARD.search(p.heading + " " + line)) == forecast and supports_amount(fact, line)
    ]


def _product_clause(topic: Commentary) -> re.Pattern:
    """Verify a relation within a clause. A shared country name alone proves nothing."""
    product = re.escape(topic.product)
    if topic.activity == "loss":
        return re.compile(rf"\bloss (?:in|of) {product} revenue\b", re.I)
    if topic.activity == "headwinds":
        return re.compile(
            rf"\bdata center segment\b[^;]*\bheadwinds (?:affecting|impacting) "
            rf"(?:[\w™®]+ ){{0,2}}{product} shipments\b",
            re.I,
        )
    if not topic.destination:
        raise ValueError("A product sales or shipments quote needs an explicit destination")
    # Allow both 'X shipments' and 'shipments of the [brand] X GPU products'.
    item = rf"{product}(?: gpu)?(?: products)?"
    subject = (
        rf"(?:{item} {topic.activity}|"
        rf"{topic.activity} of (?:the )?(?:[a-z™®]+ ){{0,2}}{item})"
    )
    destination = re.escape(topic.destination)
    if not topic.destination.endswith("-based customers"):
        destination += r"(?:-based customers)?"
    # Do not skip a word between the preposition and destination. A qualifier
    # such as 'outside of' or 'a customer outside of' reverses the relation.
    return re.compile(rf"\b{subject} to {destination}(?=$|[.,;]| (?:as|in|for|during)\b)", re.I)


def commentary_spans(
    topic: Commentary,
    hits: list[Passage],
    period: str,
    quarterly_reports: frozenset[str],
) -> list[tuple[Passage, str]]:
    """Bind product, activity and destination before offering a sentence to either selector."""
    clause = _product_clause(topic)
    return [
        (p, line)
        for p in hits
        for line in scoped_sentences(
            p,
            period,
            qualitative_context=topic.activity in ("shipments", "headwinds")
            and p.filing.accession in quarterly_reports,
        )
        if topic.forecast == bool(_FORWARD.search(p.heading + " " + line))
        and not NON_GAAP.search(line)
        and clause.search(line)
    ]
