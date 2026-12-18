"""One contract for interpreting a question, selecting facts and checking its answer."""

from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .corpus import Fact

Tool = Literal[
    "guidance",
    "actual",
    "compare",
    "margin",
    "margin_guidance",
    "operating",
    "handsets",
    "update",
    "unsupported",
]
Operation = Literal[
    "default",
    "midpoint",
    "low",
    "high",
    "width",
    "midpoint_minus_actual",
    "distance",
    "position",
    "from_low",
    "from_high",
]
Metric = Literal["revenue", "gross_margin", "operating_income", "handset_revenue", "outlook_update"]
Disclosure = Literal["reported", "forecast", "comparison", "revision"]
Reference = Literal["midpoint", "interval", "lower", "upper"]
Source = Literal["default", "cell", "statement"]
Direction = Literal["above", "below", "outside"]


@dataclass(frozen=True)
class Target:
    """A supported financial quantity. Its inputs are mandatory for every output format."""

    metric: Metric
    disclosure: Disclosure
    operation: Operation = "default"
    reference: Reference | None = None

    @property
    def tool(self) -> Tool:
        return _SOURCE[self.metric, self.disclosure]

    @property
    def required(self) -> tuple[str, ...]:
        if self.disclosure == "comparison":
            return ("guidance", "actual")
        if self.disclosure == "revision":
            return ("guidance", "margin_guidance", "update", "reaffirmed")
        return (self.tool,)

    @property
    def quotable(self) -> bool:
        return self.operation == "default" and self.disclosure in ("reported", "forecast")


_SOURCE: dict[tuple[Metric, Disclosure], Tool] = {
    ("revenue", "reported"): "actual",
    ("revenue", "forecast"): "guidance",
    ("revenue", "comparison"): "compare",
    ("gross_margin", "reported"): "margin",
    ("gross_margin", "forecast"): "margin_guidance",
    ("operating_income", "reported"): "operating",
    ("handset_revenue", "reported"): "handsets",
    ("outlook_update", "revision"): "update",
}
TOOLS = tuple(_SOURCE.values())

# The explicit API and both natural-language routes resolve to the same targets.
REVENUE = Target("revenue", "reported")
OPERATING = Target("operating_income", "reported")
MARGIN = Target("gross_margin", "reported")
HANDSETS = Target("handset_revenue", "reported")
MARGIN_RANGE = Target("gross_margin", "forecast", reference="interval")
UPDATE = Target("outlook_update", "revision")
RANGE = Target("revenue", "forecast", reference="interval")
LOW = Target("revenue", "forecast", "low", "lower")
HIGH = Target("revenue", "forecast", "high", "upper")
WIDTH = Target("revenue", "forecast", "width", "interval")
MIDPOINT = Target("revenue", "forecast", "midpoint", "midpoint")
SURPRISE = Target("revenue", "comparison", "default", "midpoint")
REVERSED = Target("revenue", "comparison", "midpoint_minus_actual", "midpoint")
DISTANCE = Target("revenue", "comparison", "distance", "interval")
FROM_LOW = Target("revenue", "comparison", "from_low", "lower")
FROM_HIGH = Target("revenue", "comparison", "from_high", "upper")
POSITION = Target("revenue", "comparison", "position", "interval")
TARGETS = {
    (t.tool, t.operation): t
    for t in (
        REVENUE,
        OPERATING,
        MARGIN,
        HANDSETS,
        MARGIN_RANGE,
        UPDATE,
        RANGE,
        LOW,
        HIGH,
        WIDTH,
        MIDPOINT,
        SURPRISE,
        REVERSED,
        DISTANCE,
        FROM_LOW,
        FROM_HIGH,
        POSITION,
    )
}


class Window(BaseModel):
    """The reporting quarter and the disclosure cutoff are different dates."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    issuer: Literal["AMD", "TSM", "NVDA", "INTC", "QCOM", "TXN", "LULU", "AMZN", "CRM"]
    period: str = Field(pattern=r"^\d{4}Q[1-4]$")
    as_of: date


class Request(Window):
    tool: Tool
    operation: Operation = "default"
    source: Source = "default"
    direction: Direction | None = None

    @classmethod
    def bind(
        cls,
        window: Window,
        target: Target,
        *,
        source: Source = "default",
        direction: Direction | None = None,
    ):
        if TARGETS.get((target.tool, target.operation)) != target:
            raise ValueError("Unsupported reference for this financial operation")
        return cls(
            **window.model_dump(),
            tool=target.tool,
            operation=target.operation,
            source=source,
            direction=direction,
        )

    @model_validator(mode="after")
    def check_operation(self):
        if (self.tool, self.operation) not in TARGETS:
            raise ValueError(f"Unsupported operation {self.operation} for {self.tool}")
        if self.source != "default" and self.tool not in ("operating", "actual"):
            raise ValueError("Cell lookups require a supported reported monetary measure")
        if self.direction:
            if self.target not in (SURPRISE, DISTANCE, FROM_LOW, FROM_HIGH):
                raise ValueError("A direction requires a comparison against a named reference")
            if self.direction == "outside" and self.target != DISTANCE:
                raise ValueError("Outside requires an interval")
        return self

    @property
    def target(self) -> Target:
        return TARGETS[self.tool, self.operation]

    def accepts(self, facts: tuple[Fact, ...]) -> bool:
        """Require the complete set of operands, in order, at this point in time."""
        return tuple(f.kind for f in facts) == self.target.required and all(
            f.filing.issuer == self.issuer
            and f.period == self.period
            and f.filing.available <= self.as_of
            for f in facts
        )
