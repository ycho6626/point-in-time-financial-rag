"""Immutable source identities and dated, curated evidence."""

import csv
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

NAMES = {
    "TSM": "TSMC",
    "AMD": "AMD",
    "NVDA": "NVIDIA",
    "INTC": "Intel",
    "QCOM": "Qualcomm",
    "TXN": "Texas Instruments",
    "LULU": "lululemon",
    "AMZN": "Amazon",
    "CRM": "Salesforce",
}
LABEL = {
    "actual": "Quarterly results / Revenue",
    "operating": "Quarterly results / Operating income",
    "margin": "Quarterly results / Gross margin",
    "handsets": "QCT segment / Handset revenue",
    "guidance": "Business outlook / Revenue guidance",
    "margin_guidance": "Business outlook / Gross margin guidance",
    "update": "Earthquake update / Revenue expected near the lower end of the original range",
    "reaffirmed": "Earthquake update / Gross margin guidance maintained",
}


class Filing(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    issuer: str
    cik: int
    accession: str = Field(pattern=r"^\d{10}-\d{2}-\d{6}$")
    form: Literal["8-K", "6-K"]
    accepted: AwareDatetime
    reported: str | None = Field(pattern=r"^\d{4}Q[1-4]$")
    url: str

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        path = f"{self.cik}/{self.accession.replace('-', '')}"
        prefix = f"https://www.sec.gov/Archives/edgar/data/{path}/"
        if not self.url.startswith(prefix) or not re.fullmatch(
            r"[\w-]+\.htm", self.url[len(prefix) :]
        ):
            raise ValueError("Exhibit URL must match its accession on www.sec.gov")
        if self.issuer not in NAMES:
            raise ValueError("Unknown issuer")
        return self

    @property
    def available(self) -> date:
        # Daily replay convention. EDGAR acceptance is not an exact public dissemination time.
        return self.accepted.astimezone(UTC).date() + timedelta(days=1)


@dataclass(frozen=True)
class Passage:
    filing: Filing
    key: str
    heading: str
    body: str
    # A table cell is identified by the source table, tr index and logical column.
    cells: tuple[tuple[int, int, int, str], ...] = ()
    is_table: bool = False

    @property
    def text(self) -> str:
        return f"{self.heading}\n{self.body}"


@dataclass(frozen=True)
class Fact:
    filing: Filing
    period: str
    kind: str
    unit: str
    anchor: str

    @property
    def key(self) -> str:
        return f"{self.filing.accession}:{self.kind}"

    @property
    def passage(self) -> Passage:
        f = self.filing
        heading = f"{NAMES[f.issuer]} ({f.issuer}) / FY{self.period} / {LABEL[self.kind]}"
        return Passage(f, self.key, heading, self.anchor)

    @property
    def values(self) -> tuple[Decimal, ...]:
        """Convert source quantities to USD millions or percentage points, never floats."""
        if self.kind == "update":
            if self.unit != "text" or self.anchor != "closer to the lower end":
                raise ValueError("Unknown qualitative update")
            return ()
        expected = (
            "percent"
            if self.kind in {"margin", "margin_guidance", "reaffirmed"}
            else "USD bn"
            if self.kind == "guidance" or self.filing.issuer == "TSM"
            else "USD k"
            if self.filing.issuer == "LULU"
            else "USD m"
        )
        if expected != self.unit:
            raise ValueError(f"Check units for {self.key}")
        # Restrict parsing to the source formats in this sample. A missing unit or
        # an accounting negative must not silently become a positive dollar value.
        if self.unit in ("USD k", "USD m"):
            # These two statements print currency only on the first line of the table.
            symbol = (
                "" if self.filing.issuer in ("AMZN", "CRM") or self.kind == "operating" else r"\$"
            )
            if not re.fullmatch(symbol + r"\d{1,3}(,\d{3})+", self.anchor):
                raise ValueError("Expected a positive USD statement cell")
        if self.filing.issuer == "CRM" and self.kind == "guidance":
            if not re.fullmatch(r"\$\d+\.\d+ - \$\d+\.\d+ [Bb]illion", self.anchor):
                raise ValueError("Expected a quarterly revenue interval")
        elif self.unit == "USD bn" and not re.fullmatch(
            r"(?:US)?\$\d+(?:\.\d+)?(?: billion|B)"
            r"(?:(?: and | to | - )(?:US)?\$\d+(?:\.\d+)?(?: billion|B)|"
            r", plus or minus (?:\d+%|\$\d+ million))?",
            self.anchor,
        ):
            raise ValueError("Unrecognized dollar range")
        if self.unit == "percent" and not re.fullmatch(
            r"\d+(?:\.\d+)?%(?: and \d+(?:\.\d+)?%)?", self.anchor
        ):
            raise ValueError("Unrecognized margin")
        nums = [Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?", self.anchor.replace(",", ""))]
        is_range = self.kind in {"guidance", "margin_guidance", "reaffirmed"}
        if len(nums) != (2 if is_range else 1):
            raise ValueError(f"Bad numeric anchor for {self.key}")
        if self.unit == "percent":
            if self.anchor.count("%") != len(nums) or max(nums) > 100:
                raise ValueError("Expected percentage points")
        elif self.unit == "USD k":
            nums = [n / 1000 for n in nums]
        elif self.unit == "USD bn":
            if "plus or minus" in self.anchor:
                mid = nums[0] * 1000
                if self.anchor.endswith("%"):
                    radius = mid * nums[1] / 100
                elif self.anchor.endswith(" million"):
                    radius = nums[1]
                else:
                    raise ValueError("Unknown forecast tolerance")
                nums = [mid - radius, mid + radius]
            else:
                nums = [x * 1000 for x in nums]
        if nums[0] <= 0 or (is_range and nums[0] >= nums[1]):
            raise ValueError(f"Bad value or inverted interval for {self.key}")
        return tuple(nums)


def previous_period(period: str) -> str:
    year, quarter = int(period[:4]), int(period[-1])
    return f"{year - 1}Q4" if quarter == 1 else f"{year}Q{quarter - 1}"


def filings(root: Path = Path("data")) -> list[Filing]:
    return [Filing.model_validate(x) for x in json.loads((root / "filings.json").read_text())]


def load_facts(root: Path = Path("data")) -> list[Fact]:
    manifest = filings(root)
    sources = {f.accession: f for f in manifest}
    if len(sources) != len(manifest):
        raise ValueError("Duplicate filing accession")
    with (root / "evidence.csv").open() as stream:
        rows = [Fact(sources[r.pop("accession")], **r) for r in csv.DictReader(stream)]
    if len({f.key for f in rows}) != len(rows):
        raise ValueError("Duplicate evidence identifiers")
    for f in rows:
        if f.kind not in LABEL or not re.fullmatch(r"\d{4}Q[1-4]", f.period):
            raise ValueError(f"Check period and label for {f.key}")
        if (
            f.kind in {"actual", "margin", "handsets", "operating"}
            and f.period != f.filing.reported
        ):
            raise ValueError(f"Result is from a different quarter for {f.key}")
        if (
            f.kind in {"guidance", "margin_guidance"}
            and previous_period(f.period) != f.filing.reported
        ):
            raise ValueError(f"Unexpected outlook period for {f.key}")
        _ = f.values
    return rows
