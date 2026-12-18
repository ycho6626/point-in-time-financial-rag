"""Keep the reporting window attached to the phrase it qualifies."""

import re
from collections.abc import Iterator

from .corpus import Passage

_ORDINAL = {"first": "1", "second": "2", "third": "3", "fourth": "4"}
_CARDINAL = {"one": "1", "two": "2", "three": "3", "four": "4"}
_YEAR = r"(?:fy\s*\d{2,4}|20\d{2})"
# One match is one window. A year elsewhere in the sentence cannot borrow
# the quarter of the release, or the quarter of a different operand.
_WINDOW = re.compile(rf"\b(?:{_YEAR}\s+q[1-4]|q[1-4](?:\s+(?:of\s+)?{_YEAR})?|{_YEAR})\b")
_OTHER_WINDOW = re.compile(
    r"\b(?:annual\w*|full[ -]year|year[ -]to[ -]date|ytd|first half|second half|"
    r"(?:six|nine|twelve|6|9|12)[ -]months?|(?:prior|next|previous|last) (?:quarter|year)|"
    r"(?:for|during|of) (?:the )?(?:fiscal )?year|year (?:ending|ended)|fiscal year results)\b",
    re.I,
)
_SENTENCES = re.compile(r"(?<!\b[A-Z]\.)(?<=[.?!]) +")


def fiscal_period(value: str) -> str:
    """Accept the quarter as displayed in the app or in the underlying ledger."""
    period = value.strip().upper().removeprefix("FY")
    if not re.fullmatch(r"[0-9]{4}Q[1-4]", period):
        raise ValueError("Use a fiscal quarter such as 2026Q3 or FY2026Q3.")
    return period


def normalize_labels(text: str) -> str:
    """Canonicalize a quarter without merging labels from separate phrases."""
    text = re.sub(
        r"\bfiscal\s+(?=20\d\d\b|q[1-4]\b|quarter\b|(?:first|second|third|fourth)\b)",
        "",
        text.casefold(),
    )
    text = re.sub(
        r"\b(first|second|third|fourth)[ -]quarter\b", lambda m: "q" + _ORDINAL[m[1]], text
    )
    text = re.sub(r"\b([1-4])(?:st|nd|rd|th)[ -]quarter\b", r"q\1", text)
    text = re.sub(
        r"\bquarter[ -]+(one|two|three|four|[1-4])\b",
        lambda m: "q" + _CARDINAL.get(m[1], m[1]),
        text,
    )
    text = re.sub(r"\b([1-4])q(?=\d|\b)", r"q\1", text)
    text = re.sub(r"\bfy\s*(?=q[1-4])", "", text)
    text = re.sub(r"(?<=\d)(?=q[1-4]|fy\d)|(?<=q[1-4])(?=\d)", " ", text)
    return re.sub(r"\b(q[1-4])\s*['’]?(\d\d)\b", r"\1 fy\2", text)


def label_match(normalized: str, target: str) -> bool | None:
    found = False
    for match in _WINDOW.finditer(normalized):
        window = match[0]
        quarter = re.search(r"q([1-4])", window)
        if not quarter or quarter[1] != target[-1]:
            return False
        year = re.search(r"\d{2,4}", window)
        if year and year[0] not in (target[:4], target[2:4]):
            return False
        found = True
    return True if found else None


def bind_question_period(text: str, target: str) -> str | None:
    """Retain an explicit quarter until a production binds it to a financial operand."""
    if "@" in text:
        return None
    normalized = normalize_labels(text)
    scope = label_match(normalized, target)
    if scope is False:
        return None
    if scope is None:
        return normalized
    # There is no source-date slot in this interface. A request containing
    # both a named source and a date is ambiguous in either word order.
    if re.search(
        r"\b(?:release|filing|statement|(?:the|a|quarterly|earnings) report)\b", normalized
    ):
        return None
    marked = _WINDOW.sub("@", normalized)
    # A leading quarter can set the topic of the whole request. Internal
    # markers survive, including in the complement of a preposition.
    if marked.startswith("@ ") or marked.startswith(("@.", "@,")):
        marked = marked[1:].lstrip(" .,")
    return marked


def remove_matching_labels(text: str, target: str) -> str | None:
    """Strip validated local periods from the subject of an exhibit sentence."""
    normalized = normalize_labels(text)
    if label_match(normalized, target) is False:
        return None
    return " ".join(_WINDOW.sub(" ", normalized).split())


def quarter_match(text: str, target: str) -> bool | None:
    """True for the requested quarter, False for conflicting windows, None if unmarked."""
    # A trailing growth comparison cannot set the period of the preceding level.
    text = re.split(
        r",\s+(?:(?:up|down)\s+\d|which (?:increased|decreased|rose|fell)\b)",
        text,
        maxsplit=1,
        flags=re.I,
    )[0]
    if _OTHER_WINDOW.search(text):
        return False
    # A comparator may name another year after the amount. It cannot supply
    # the period that governs the reported figure.
    normalized = normalize_labels(text)
    lead = re.split(r"\b(?:compared (?:with|to)|excluding|versus)\b", normalized, maxsplit=1)[0]
    scope = label_match(lead, target)
    if scope is None and _WINDOW.search(normalized):
        return False
    return scope


def quarterly_title(first: Passage, target: str) -> bool:
    """Only a quarter-specific results headline can anchor undated qualitative commentary."""
    return any(
        re.search(r"\b(?:reports?|results|earnings)\b", line, re.I)
        and quarter_match(line, target) is True
        for line in first.body.splitlines()
    )


def scoped_sentences(
    passage: Passage, target: str, *, qualitative_context: bool = False
) -> Iterator[str]:
    """Carry local scope within a paragraph, resetting it at each new paragraph."""
    if passage.is_table:
        return
    heading = quarter_match(passage.heading, target)
    if heading is False:
        return
    # A release headline can head the bullet list immediately under it. Do not
    # let it confer scope on another section or an undated prose paragraph.
    bullet_heading = False
    for index, paragraph in enumerate(passage.body.splitlines()):
        if index == 0 and re.search(r"\b(?:announces?|reports?)\b.*\bresults\b", paragraph, re.I):
            bullet_heading = quarter_match(paragraph, target) is True
        elif not paragraph.lstrip().startswith(("•", "▪")):
            bullet_heading = False
        current = heading if heading is not None else (bullet_heading or qualitative_context)
        for fragment in _SENTENCES.split(paragraph):
            line = fragment.strip(" •")
            scope = quarter_match(line, target)
            if scope is not None:
                current = scope
            if current and 15 <= len(line) <= 400:
                yield line
