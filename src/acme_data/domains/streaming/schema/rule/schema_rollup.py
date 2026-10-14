"""Schema rollups: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaRollupStatus(StrEnum):
    """Where a schema rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SchemaRollup:
    """A schema rollup. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    reviewer: str
    bytes_scanned: int
    sample_rate: float
    status: SchemaRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SchemaRollupStatus) -> bool:
        match self.status:
            case SchemaRollupStatus.OPEN:
                match next_:
                    case SchemaRollupStatus.IN_REVIEW:
                        return True
                return False
            case SchemaRollupStatus.IN_REVIEW:
                return next_ == SchemaRollupStatus.ARCHIVED
            case SchemaRollupStatus.RESOLVED:
                match next_:
                    case SchemaRollupStatus.REOPENED | SchemaRollupStatus.ARCHIVED:
                        return True
                return False
            case SchemaRollupStatus.REOPENED:
                return next_ == SchemaRollupStatus.ARCHIVED
        return False

    def move_to(self, next_: SchemaRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema rollup'} {self.code}"

    def projected_value(self) -> float:
        return round(self.sample_rate + float(self.bytes_scanned), 2)

    def copy(self) -> SchemaRollup:
        return SchemaRollup(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            reviewer=self.reviewer,
            bytes_scanned=self.bytes_scanned,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_rollup(code: str, name: str) -> SchemaRollup:
    """Starts a schema rollup in status open."""
    return SchemaRollup(
        code=code,
        name=name,
        maximum=0.0,
        reviewer="",
        bytes_scanned=0,
        sample_rate=0.0,
        status=SchemaRollupStatus.OPEN,
    )


class SchemaRollupRule(Protocol):
    """A rule a schema rollup must pass. Check returns its problems, or none."""

    def check(self, item: SchemaRollup) -> list[str]: ...


@dataclass
class SchemaRollupRequiredCodeRule:
    message: str

    def check(self, item: SchemaRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaRollupCodeLengthRule:
    max_length: int

    def check(self, item: SchemaRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaRollupMaximumRangeRule:
    min: float
    max: float

    def check(self, item: SchemaRollup) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class SchemaRollupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: SchemaRollup) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SchemaRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class SchemaRollupValidator:
    """Runs every rule of a schema rollup."""

    rules: list[SchemaRollupRule]

    def validate(self, item: SchemaRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_rollup_validator() -> SchemaRollupValidator:
    return SchemaRollupValidator(
        rules=[SchemaRollupRequiredCodeRule(message="schema rollup needs an entry"), SchemaRollupCodeLengthRule(max_length=255), SchemaRollupMaximumRangeRule(min=0.9, max=3808.6), SchemaRollupBytesScannedRangeRule(min=120, max=1000), SchemaRollupAllowedCodeRule(allowed=["legacy"])],
    )


class SchemaRollupAdjuster(Protocol):
    """One step of the schema rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaRollup, value: float) -> float: ...


@dataclass
class TieredSchemaRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaRollupMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: SchemaRollup, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RoundingSchemaRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSchemaRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSchemaRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameSchemaRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SchemaRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaRollupEngine:
    """Runs the schema rollup steps in order and keeps a trace of each."""

    steps: list[SchemaRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SchemaRollup) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schema_rollup_engine(flags: Registry) -> SchemaRollupEngine:
    return SchemaRollupEngine(
        steps=[TieredSchemaRollupAdjuster(bounds=[2282.0, 5024.0], rates=[0.83, 1.17]), SchemaRollupMaximumOffsetAdjuster(weight=0.85), RoundingSchemaRollupAdjuster(step=0.5), PercentSchemaRollupAdjuster(percent=13.9), FlaggedSchemaRollupAdjuster(flags=flags, flag="schema-rollup-manual", percent=3.8), NameSchemaRollupAdjuster(factors={"east": 1.05, "north": 0.77})],
        trace=[],
        floor=3.6,
        ceiling=83042.9,
    )


@dataclass
class SchemaRollupReport:
    """Totals of schema rollups by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_schema_rollup_report(title: str, items: list[SchemaRollup], clock: Clock) -> SchemaRollupReport:
    groups: dict[str, list[SchemaRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return SchemaRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schema_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_schema_rollup_code(code: str) -> str:
    """Puts a schema rollup code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"
