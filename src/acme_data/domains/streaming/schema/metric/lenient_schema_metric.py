"""Lenient schema metrics: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.claim.schema_rule import schema_rule_weight
from acme_data.domains.streaming.schema.claim.schema_snapshot import SchemaSnapshot
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class LenientSchemaMetricStatus(StrEnum):
    """Where a lenient schema metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientSchemaMetric:
    """A lenient schema metric. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    active: bool
    tags: list[str]
    bytes_scanned: int
    column: str
    status: LenientSchemaMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSchemaMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientSchemaMetricStatus) -> bool:
        match self.status:
            case LenientSchemaMetricStatus.CREATED:
                match next_:
                    case LenientSchemaMetricStatus.RETIRED:
                        return True
                return False
            case LenientSchemaMetricStatus.VALIDATED:
                return next_ == LenientSchemaMetricStatus.PUBLISHED or next_ == LenientSchemaMetricStatus.RETIRED
            case LenientSchemaMetricStatus.PUBLISHED:
                match next_:
                    case LenientSchemaMetricStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientSchemaMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schema metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient schema metric'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.bytes_scanned) * self.budget, 2)

    def copy(self) -> LenientSchemaMetric:
        return LenientSchemaMetric(
            code=self.code,
            name=self.name,
            budget=self.budget,
            active=self.active,
            tags=self.tags,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_schema_metric(code: str, name: str) -> LenientSchemaMetric:
    """Starts a lenient schema metric in status created."""
    return LenientSchemaMetric(
        code=code,
        name=name,
        budget=0.0,
        active=False,
        tags=[],
        bytes_scanned=0,
        column="",
        status=LenientSchemaMetricStatus.CREATED,
    )


class LenientSchemaMetricRule(Protocol):
    """A rule a lenient schema metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientSchemaMetric) -> list[str]: ...


@dataclass
class LenientSchemaMetricRequiredCodeRule:
    message: str

    def check(self, item: LenientSchemaMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSchemaMetricBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LenientSchemaMetric) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSchemaMetricActiveGuardRule:
    limit: float

    def check(self, item: LenientSchemaMetric) -> list[str]:
        if item.active and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while active"]
        return []


@dataclass
class LenientSchemaMetricCodePrefixRule:
    prefix: str

    def check(self, item: LenientSchemaMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientSchemaMetricNameLengthRule:
    max_length: int

    def check(self, item: LenientSchemaMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaMetricValidator:
    """Runs every rule of a lenient schema metric."""

    rules: list[LenientSchemaMetricRule]

    def validate(self, item: LenientSchemaMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientSchemaMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSchemaMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schema_metric_validator() -> LenientSchemaMetricValidator:
    return LenientSchemaMetricValidator(
        rules=[LenientSchemaMetricRequiredCodeRule(message="lenient schema metric needs an entry"), LenientSchemaMetricBudgetRangeRule(min=3.0, max=2444.9), LenientSchemaMetricActiveGuardRule(limit=5.4), LenientSchemaMetricCodePrefixRule(prefix="REF"), LenientSchemaMetricNameLengthRule(max_length=80)],
    )


class LenientSchemaMetricFactor(Protocol):
    """One step of the lenient schema metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientSchemaMetric, value: float) -> float: ...


@dataclass
class MinimumLenientSchemaMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientSchemaMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLenientSchemaMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientSchemaMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientSchemaMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientSchemaMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientSchemaMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientSchemaMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientSchemaMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientSchemaMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientSchemaMetricEngine:
    """Runs the lenient schema metric steps in order and keeps a trace of each."""

    steps: list[LenientSchemaMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientSchemaMetric) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientSchemaMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_schema_metric_engine(flags: Registry) -> LenientSchemaMetricEngine:
    return LenientSchemaMetricEngine(
        steps=[MinimumLenientSchemaMetricAdjuster(minimum=17.7), PercentLenientSchemaMetricAdjuster(percent=11.0), TieredLenientSchemaMetricAdjuster(bounds=[2020.0, 7808.0, 8463.0, 9217.0], rates=[1.15, 1.0, 1.15, 1.08]), CapLenientSchemaMetricAdjuster(cap=25135.0), FlaggedLenientSchemaMetricAdjuster(flags=flags, flag="lenient-schema-metric-lenient", percent=-5.5)],
        trace=[],
        floor=4.1,
        ceiling=82353.3,
    )


def lenient_schema_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1604.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1604.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_schema_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_schema_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_schema_snapshots_for_metric(items: list[SchemaSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_lenient_schema_metrics_from_snapshot(items: list[SchemaSnapshot]) -> list[LenientSchemaMetric]:
    out: list[LenientSchemaMetric] = []
    for item in items:
        derived = new_lenient_schema_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_lenient_schema_metric(item: LenientSchemaMetric) -> float:
    return schema_rule_weight(9, True)
