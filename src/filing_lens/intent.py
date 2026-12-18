"""A closed language for quarterly financial requests.

Each production must consume the whole question. A supported word in the
wrong role is as much a reason to decline as an unknown word.
"""

import re
from dataclasses import dataclass
from typing import Literal
from unicodedata import normalize

from . import contract as c
from .corpus import NAMES
from .periods import bind_question_period


@dataclass(frozen=True)
class Intent:
    target: c.Target
    output: Literal["number", "quote"]
    source: c.Source = "default"
    direction: c.Direction | None = None

    @property
    def tool(self):
        return "search" if self.output == "quote" else self.target.tool


@dataclass(frozen=True)
class Commentary:
    """Product commentary has its own language and cannot supply a company figure."""

    forecast: bool
    product: str
    activity: Literal["sales", "shipments", "loss", "headwinds"]
    destination: str | None = None
    tool: Literal["search"] = "search"


_ALIASES = {s.casefold(): ticker for ticker, name in NAMES.items() for s in (ticker, name)}
NON_GAAP = re.compile(r"\b(?:non[\W_]*gaap|adjusted)\b", re.I)


def normalize_request(question: str, issuer: str, period: str) -> str | None:
    """Validate caller-supplied context without removing semantic qualifiers."""
    text = normalize("NFKC", question).casefold().replace("’", "'")
    text = re.sub(r"\bu\.\s*s\.(?:\s*a\.)?", "us ", text)
    text = " ".join(text.split())
    text = re.sub(r"\bus dollars?\b", "usd", text)
    text = re.sub(r"\bus gaap\b", "gaap", text)
    if NON_GAAP.search(text) or (issuer == "TSM" and re.search(r"\bgaap\b", text)):
        return None
    for alias, ticker in sorted(_ALIASES.items(), key=lambda pair: -len(pair[0])):
        pattern = rf"\b{re.escape(alias)}\b(?:'s\b)?"
        if re.search(pattern, text):
            if ticker != issuer:
                return None
            text = re.sub(pattern, " ", text)
    text = re.sub(r"\b(prior|earlier)[-–]release\b", r"\1 release", text)
    text = text.replace("top-line", "top line").replace("mid-point", "midpoint")
    text = re.sub(
        r"\s*[-−–—]\s*(?=(?:actuals?|reported|realized|the|sales|revenues?|midpoint|guidance)\b)",
        " minus ",
        text,
    )
    return bind_question_period(" ".join(text.split()), period)


def parse_intent(text: str | None, issuer: str) -> Intent | Commentary | None:
    """No priority rules. A unique meaning is required before any retrieval."""
    if not text:
        return None
    body = text.removeprefix("please ").removesuffix("?").removesuffix(".").strip()
    matches: set[Intent | Commentary] = {
        intent for pattern, intent in _GRAMMAR if pattern.fullmatch(body)
    }
    for pattern, forecast, activity in _TOPICS:
        if match := pattern.fullmatch(body):
            matches.add(Commentary(forecast, activity=activity, **match.groupdict()))
    if len(matches) != 1:
        return None
    intent = matches.pop()
    if isinstance(intent, Intent):
        if intent.target == c.UPDATE and issuer != "TSM":
            return None
        if intent.target == c.HANDSETS and issuer != "QCOM":
            return None
    return intent


def rule_route(text: str | None, issuer: str) -> str:
    intent = parse_intent(text, issuer)
    return intent.tool if intent else "unsupported"


def scope_conflict(text: str, tool: str, issuer: str = "") -> bool:
    return tool != "unsupported" and tool != rule_route(text, issuer)


# Noun phrases. @ denotes a quarter that has already matched the locked period.
_ART = r"(?:(?:the|its) )?"
_Q = r"(?:(?:quarterly|@) )?"
_WHEN = r"(?: (?:for|in|during) (?:(?:the|this) )?(?:quarter|@)| @)?"
_FIRM = r"(?:(?:the company|the firm|management) )?"
_BE = r"(?:was|were|is|are)"
_REQUEST = rf"(?:(?:what {_BE}|how (?:much|large) {_BE}|give(?: me)?|report|show(?: me)?|find|recover|calculate|compute|provide) )?"
_REPORTED = r"(?:(?:reported|actual|realized) )?"
_SALES = r"(?:(?:consolidated )?(?:total )?(?:net )?)(?:sales|revenues?|top line)"
_MARGIN = r"gross (?:profit )?margin"
_OPERATING = r"(?:consolidated )?(?:operating (?:income|profit)|income from operations)"
_HANDSETS = r"(?:qct )?handsets? (?:sales|revenues?)"
_FORECAST = r"(?:outlook|guidance|guide|forecast|projection)"
_INTERVAL = r"(?:range|interval|band|bounds)"
_BOUNDS = r"(?:(?:low and high|high and low|lower and upper|upper and lower) (?:ends|bounds))"
_PREDICT = r"(?:project|forecast|expect)"
_ISSUE = rf"(?:{_PREDICT}|issue|give|set)"
_VINTAGE = r"(?:(?:initial|original|prior|earlier|management) )?"
_PROJECTED = r"(?:(?:expected|forecasted|projected|guided) )?"
_SPAN = rf"(?:{_FORECAST}(?: {_INTERVAL})?|{_INTERVAL})"
_MID = r"(?:midpoint|middle|center)"
_BOTTOM = r"(?:low|lower|bottom) (?:end|bound)|floor|bottom"
_TOP = r"(?:high|upper|top) (?:end|bound)|ceiling|top"
_STATUS = rf"(?:{_REPORTED}{_Q}|{_Q}{_REPORTED})"
_REAL = rf"{_ART}{_STATUS}{_SALES}"
_UNIT = r"(?: in (?:usd|(?:usd )?millions?))?"
_STATEMENT = (
    r"(?:in|from|on) (?:the )?(?:(?:consolidated |quarterly )?"
    r"(?:income statement|statement of (?:operations|income|earnings))|"
    r"(?:consolidated|quarterly) statement)"
)


def _forecast(metric: str, *, interval: bool = False) -> str:
    """Only an explicit forecast, interval or forecast adjective modifies the metric."""
    span = rf"(?:{_FORECAST} )?{_INTERVAL}" if interval else _SPAN
    forms = [
        rf"{_PROJECTED}{_Q}{metric} {span}",
        rf"{_Q}{span} for {_ART}{_Q}{metric}",
    ]
    if not interval:
        forms.append(rf"(?:expected|projected|forecasted|guided) {_Q}{metric}")
    return rf"{_ART}{_VINTAGE}(?:{'|'.join(forms)})"


def _reference(label: str, *, named: bool) -> str:
    """A standalone projection must name revenue. In comparisons the actual can name it."""
    basis = _forecast(_SALES)
    if not named:
        basis = rf"(?:{basis}|{_ART}{_VINTAGE}{_PROJECTED}{_SPAN})"
    return rf"(?:{_ART}(?:{label}) of {basis}|{basis} (?:{label}))"


def _number(
    target: c.Target,
    *forms: str,
    source: c.Source = "default",
    direction: c.Direction | None = None,
):
    for form in forms:
        yield re.compile(form), Intent(target, "number", source, direction)


def _direct(target: c.Target, noun: str, suffix: str = ""):
    """Only a plain level or forecast can request a verbatim prose quotation."""
    yield from _number(target, rf"{_REQUEST}{noun}{suffix}{_WHEN}")
    # A verbatim quotation cannot be converted to a requested display unit.
    yield re.compile(rf"(?:quote|excerpt) {noun}{_WHEN}"), Intent(target, "quote")


def _levels():
    for target, metric in (
        (c.REVENUE, _SALES),
        (c.MARGIN, _MARGIN),
        (c.OPERATING, _OPERATING),
        (c.HANDSETS, _HANDSETS),
    ):
        unit = "" if target == c.MARGIN else _UNIT
        bare = rf"{_Q}(?:gaap )?{metric}"
        noun = rf"{_ART}{_STATUS}(?:gaap )?{metric}"
        yield from _direct(target, noun, unit)
        yield from _number(
            target,
            rf"{_REQUEST}{_ART}(?:amount|level) of {noun}{unit}{_WHEN}",
            rf"{_REQUEST}{noun} (?:figure|amount|level){unit}{_WHEN}",
            rf"(?:how much|what(?: level of)?) {bare} did {_FIRM}(?:report|record|book|generate|achieve){unit}{_WHEN}",
            rf"how much {bare} {_BE} (?:reported|realized){unit}{_WHEN}",
            rf"how much did {_FIRM}(?:report|earn|book|record|generate) in {bare}{unit}{_WHEN}",
            rf"(?:where|what) did {_FIRM}report (?:for )?{noun}{unit}{_WHEN}",
            rf"where did {noun} (?:land|finish){unit}{_WHEN}",
        )
        if target in (c.REVENUE, c.OPERATING):
            yield from _number(target, rf"{_REQUEST}{noun}(?: figure)? in the filing{_WHEN}")
            yield from _number(
                target,
                rf"{_REQUEST}{_ART}(?:precise|exact) {_REPORTED}{bare}{unit}{_WHEN}",
                source="cell",
            )
            yield from _number(
                target,
                rf"{_REQUEST}{_ART}(?:(?:precise|exact) )?{_REPORTED}{bare}(?: figure)? {_STATEMENT}{unit}{_WHEN}",
                source="statement",
            )
    yield from _number(c.HANDSETS, rf"how much {_SALES} did (?:qct )?handsets? generate{_WHEN}")


def _forecasts():
    for target, metric in ((c.RANGE, _SALES), (c.MARGIN_RANGE, _MARGIN)):
        noun = _forecast(metric)
        yield from _direct(target, noun)
        yield from _number(
            target,
            rf"{_REQUEST}{noun} (?:at|in|from) the (?:prior|earlier) release",
            rf"(?:what|which) {_Q}{metric} did {_FIRM}{_PREDICT}{_WHEN}",
            rf"(?:what|which) {_Q}{metric} {_INTERVAL} did {_FIRM}{_ISSUE}{_WHEN}",
            rf"(?:what|which) (?:{_INTERVAL}|{_BOUNDS}) did {_FIRM}{_ISSUE} for {_ART}{_Q}{metric}{_WHEN}",
            rf"what {_INTERVAL} was projected for {_ART}{_Q}{metric}{_WHEN}",
            rf"where (?:{_BE}|did {_FIRM}set) {noun}{_WHEN}",
            rf"{_REQUEST}{_ART}{_BOUNDS} of {noun}{_WHEN}",
        )
    for target, label in (
        (c.LOW, _BOTTOM),
        (c.HIGH, _TOP),
        (c.WIDTH, "width|spread"),
        (c.MIDPOINT, _MID),
    ):
        yield from _number(target, rf"{_REQUEST}{_reference(label, named=True)}{_WHEN}")
    yield from _number(
        c.WIDTH,
        rf"how wide {_BE} {_forecast(_SALES)}{_WHEN}",
        rf"{_REQUEST}{_ART}difference between {_ART}{_BOUNDS} of {_forecast(_SALES)}{_WHEN}",
    )


def _subtraction(left: str, point: str):
    for target, first, second in ((c.SURPRISE, left, point), (c.REVERSED, point, left)):
        yield from _number(
            target,
            rf"{_REQUEST}{first} (?:minus|less) {second}{_WHEN}",
            rf"subtract {second} from {first}{_WHEN}",
        )


# Required side of actual revenue, direct relation, inverse relation, verb.
_DIRECTIONS = (
    ("above", "(?:above|over)", "(?:below|under)", "(?:beat|clear|exceed)"),
    ("below", "(?:below|under)", "(?:above|over)", "(?:miss|fall short of)"),
)


def _directional(target: c.Target, reference: str, named: str):
    """Normalize every direction to the side on which reported revenue must lie."""
    how = r"how (?:far|much)"
    for side, relation, inverse, verb in _DIRECTIONS:
        yield from _number(
            target,
            rf"(?:{how} )?{_BE} {_REAL} {relation} {reference}{_WHEN}",
            rf"{how} {relation} {reference} {_BE} {_REAL}{_WHEN}",
            rf"{how} {_BE} {reference} {inverse} {_REAL}{_WHEN}",
            rf"{how} {inverse} {_REAL} {_BE} {reference}{_WHEN}",
            direction=side,
        )
        for clause in (rf"{_REAL} {verb} {reference}", rf"{_FIRM}{verb} {named}"):
            yield from _number(
                target,
                rf"(?:by )?{how} did {clause}{_WHEN}",
                rf"did {clause}(?:,? and by how much)?{_WHEN}",
                direction=side,
            )


def _comparisons():
    """Bind operands by clause structure, including inverted questions."""
    guide = rf"(?:{_forecast(_SALES)}|{_ART}{_VINTAGE}{_SPAN})"
    interval = (
        rf"(?:{_forecast(_SALES, interval=True)}|{_ART}{_VINTAGE}(?:{_FORECAST} )?{_INTERVAL})"
    )
    mid = rf"(?:{_reference(_MID, named=False)}|the midpoint)"
    # If the actual is unnamed, the other operand must specify the metric.
    for actual, named in ((_REAL, False), (rf"{_ART}actuals?", True)):
        point = rf"(?:{_reference(_MID, named=named)}|{_ART}{_SALES} midpoint)"
        yield from _subtraction(actual, point)

    # A one-sided question requests a magnitude, even if the reference is
    # the grammatical subject. A two-sided question keeps the signed convention.
    yield from _directional(c.SURPRISE, mid, _reference(_MID, named=True))
    for target, label in ((c.FROM_LOW, _BOTTOM), (c.FROM_HIGH, _TOP)):
        yield from _directional(
            target, _reference(label, named=False), _reference(label, named=True)
        )
    yield from _directional(c.DISTANCE, interval, _forecast(_SALES, interval=True))
    yield from _number(
        c.DISTANCE,
        rf"how (?:far|much) {_BE} {_REAL} (?:outside|beyond) {interval}{_WHEN}",
        rf"how (?:far|much) (?:outside|beyond) {interval} {_BE} {_REAL}{_WHEN}",
        direction="outside",
    )

    comparison = r"(?:beat or miss|meet)"
    followup = r"(?:,? and by how much)?"
    yield from _number(
        c.SURPRISE,
        rf"(?:by how much )?did {_REAL} {comparison} {mid}{followup}{_WHEN}",
        rf"(?:by how much )?did {_FIRM}{comparison} {_reference(_MID, named=True)}{followup}{_WHEN}",
        rf"{_BE} {_REAL} (?:above or below|below or above) {mid}{followup}{_WHEN}",
        rf"(?:how|by how much) did {_REAL} (?:compare (?:with|to)|differ from) {mid}{_WHEN}",
        rf"compare {_REAL} (?:with|to|against) {mid}{_WHEN}",
        rf"how far (?:{_BE} {_REAL} from {mid}|from {mid} {_BE} {_REAL}){_WHEN}",
        rf"{_REQUEST}{_ART}(?:gap|difference) between {_REAL} and {mid}{_WHEN}",
        rf"{_REQUEST}{_REAL} (?:gap|difference|surprise) (?:to|against|versus|relative to) {mid}{_WHEN}",
        rf"{_REQUEST}{_REAL} surprise{_WHEN}",
        rf"{_BE} {_REAL} (?:at|equal to) {mid}{_WHEN}",
    )
    # A named endpoint, an interval and its midpoint are distinct references.
    for target, reference in (
        (c.FROM_LOW, _reference(_BOTTOM, named=False)),
        (c.FROM_HIGH, _reference(_TOP, named=False)),
        (c.DISTANCE, interval),
    ):
        yield from _number(
            target,
            rf"how (?:far|much) {_BE} {_REAL} from {reference}{_WHEN}",
            rf"how (?:far|much) from {reference} {_BE} {_REAL}{_WHEN}",
            rf"{_REQUEST}{_ART}distance (?:of|from) {_REAL} (?:from|to) {reference}{_WHEN}",
        )
        if target != c.DISTANCE:
            yield from _number(
                target,
                rf"{_BE} {_REAL} (?:at|equal to) {reference}{_WHEN}",
                rf"did {_FIRM}(?:generate|report|record|book) {_REAL} at {reference}{_WHEN}",
                rf"did {_REAL} {comparison} {reference}{followup}{_WHEN}",
            )
    # A direction without an amount can also refer to the guidance as a whole.
    for side, _, _, verb in _DIRECTIONS:
        yield from _number(
            c.DISTANCE,
            rf"did {_REAL} {verb} {guide}{_WHEN}",
            rf"did {_FIRM}{verb} {_forecast(_SALES)}{_WHEN}",
            rf"{_BE} {_REAL} {side} {guide}{_WHEN}",
            direction=side,
        )
    relation = r"(?:inside|in|within|in line with|outside|relative to|against)"
    yield from _number(
        c.POSITION,
        rf"{_BE} {_REAL} {relation} {guide}{_WHEN}",
        rf"where {_BE} {_REAL} {relation} {guide}{_WHEN}",
        rf"(?:where )?did {_REAL} (?:land|fall|sit|finish) {relation} {guide}{_WHEN}",
        rf"did {_REAL} {comparison} {guide}{_WHEN}",
        rf"did {_FIRM}{comparison} {_forecast(_SALES)}{_WHEN}",
        rf"(?:compare {_REAL} (?:with|to|against)|how did {_REAL} compare (?:with|to)) {guide}{_WHEN}",
    )


def _revisions():
    event = r"the (?:taiwan )?earthquake"
    subjects = rf"(?:{_forecast(_SALES)}(?: and {_forecast(_MARGIN)})?|{_forecast(_MARGIN)})"
    yield from _number(
        c.UPDATE,
        rf"after {event},? what happened to {subjects}",
        rf"what happened to {subjects} after {event}",
        rf"did {event} change {subjects}",
    )


def _commentary():
    """A single regional sentence cannot establish total product sales or shipments."""
    product = r"(?P<product>[a-z]+\d+[a-z0-9]*)"
    destination = r"to (?P<destination>[a-z]+(?:-based customers)?)"
    for activity in ("sales", "shipments"):
        for subject in (rf"{product} {activity}", rf"{activity} of {product}(?: products)?"):
            topic = rf"{subject} {destination}"
            forms = (
                (True, rf"what did {_FIRM}assume about {topic} in the {_FORECAST}"),
                (True, rf"quote {_ART}{_FORECAST} (?:about|on|for) {topic}"),
                (False, rf"quote {_ART}{_Q}results (?:about|on|for) {topic}"),
                (False, rf"quote what {_Q}results included from {topic}"),
            )
            for forecast, form in forms:
                yield re.compile(form), forecast, activity
    loss = rf"quote {_ART}projected loss of {product} revenue in the {_FORECAST}"
    yield re.compile(loss), True, "loss"
    headwinds = rf"quote {_ART}headwinds affecting {product} shipments in data center"
    yield re.compile(headwinds), False, "headwinds"


_GRAMMAR = (*_levels(), *_forecasts(), *_comparisons(), *_revisions())
_TOPICS = tuple(_commentary())
