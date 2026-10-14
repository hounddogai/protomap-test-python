"""Schema baselines: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaBaselineStatus(StrEnum):
    """Where a schema baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SchemaBaseline:
    """The record of a schema baseline and its current status."""

    code: str
    title: str
    watermark: int
    label: str
    score: float
    ends_at: int
    external_ref: str
    bytes_scanned: int
    row_count: int
    archived: bool
    status: SchemaBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SchemaBaselineStatus) -> bool:
        match self.status:
            case SchemaBaselineStatus.PROPOSED:
                match next_:
                    case SchemaBaselineStatus.REJECTED | SchemaBaselineStatus.WITHDRAWN:
                        return True
                return False
            case SchemaBaselineStatus.APPROVED:
                match next_:
                    case SchemaBaselineStatus.REJECTED | SchemaBaselineStatus.WITHDRAWN:
                        return True
                return False
            case SchemaBaselineStatus.REJECTED:
                match next_:
                    case SchemaBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.watermark), 2)

    def copy(self) -> SchemaBaseline:
        return SchemaBaseline(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            label=self.label,
            score=self.score,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schema_baseline(code: str, title: str) -> SchemaBaseline:
    """Starts a schema baseline in status proposed."""
    return SchemaBaseline(
        code=code,
        title=title,
        watermark=0,
        label="",
        score=0.0,
        ends_at=0,
        external_ref="",
        bytes_scanned=0,
        row_count=0,
        archived=False,
        status=SchemaBaselineStatus.PROPOSED,
    )


class SchemaBaselineRule(Protocol):
    """A rule a schema baseline must pass. Check returns its problems, or none."""

    def check(self, item: SchemaBaseline) -> list[str]: ...


@dataclass
class SchemaBaselineEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SchemaBaseline) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaBaselineRequiredExternalRefRule:
    message: str

    def check(self, item: SchemaBaseline) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaBaselineRequiredLabelRule:
    message: str

    def check(self, item: SchemaBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaBaselineTitleLengthRule:
    max_length: int

    def check(self, item: SchemaBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaBaselineCodeLengthRule:
    max_length: int

    def check(self, item: SchemaBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaBaselineValidator:
    """Runs every rule of a schema baseline."""

    rules: list[SchemaBaselineRule]

    def validate(self, item: SchemaBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_baseline_validator() -> SchemaBaselineValidator:
    return SchemaBaselineValidator(
        rules=[SchemaBaselineEndsAtRangeRule(min=64, max=80), SchemaBaselineRequiredExternalRefRule(message="schema baseline needs an entry"), SchemaBaselineRequiredLabelRule(message="schema baseline needs an entry"), SchemaBaselineTitleLengthRule(max_length=3600), SchemaBaselineCodeLengthRule(max_length=80)],
    )


class SchemaBaselineModifier(Protocol):
    """One step of the schema baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaBaseline, value: float) -> float: ...


@dataclass
class CapSchemaBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSchemaBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSchemaBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SchemaBaselineEngine:
    """Runs the schema baseline steps in order and keeps a trace of each."""

    steps: list[SchemaBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaBaseline) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_baseline_engine() -> SchemaBaselineEngine:
    return SchemaBaselineEngine(
        steps=[CapSchemaBaselineAdjuster(cap=3956.0), PercentSchemaBaselineAdjuster(percent=19.9), MinimumSchemaBaselineAdjuster(minimum=9.5)],
        trace=[],
        floor=3.6,
        ceiling=64678.8,
    )


@dataclass
class SchemaBaselineReport:
    """Totals of schema baselines by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_schema_baseline_report(title: str, items: list[SchemaBaseline], clock: Clock) -> SchemaBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SchemaBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_schema_baseline(score: float) -> str:
    """Names the band a schema baseline score falls in."""
    if score < 17.4:
        return "elevated"
    if score < 51.2:
        return "low"
    if score < 96.1:
        return "high"
    return "ok"


def probe_schema_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_schema_baseline_code(code: str) -> str:
    """Puts a schema baseline code in its canonical SB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SB-"):
        return clean
    return f"SB-{clean.replace(' ', '-')}"
