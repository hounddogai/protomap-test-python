"""Schema exceptions: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaExceptionStatus(StrEnum):
    """Where a schema exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SchemaException:
    """A schema exception. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    locale: str
    weight: float
    status: SchemaExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaExceptionStatus) -> bool:
        match self.status:
            case SchemaExceptionStatus.REQUESTED:
                return next_ == SchemaExceptionStatus.GRANTED
            case SchemaExceptionStatus.GRANTED:
                return next_ == SchemaExceptionStatus.REVOKED
            case SchemaExceptionStatus.REVOKED:
                return next_ == SchemaExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: SchemaExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema exception'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> SchemaException:
        return SchemaException(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            locale=self.locale,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_schema_exception(code: str, title: str) -> SchemaException:
    """Starts a schema exception in status requested."""
    return SchemaException(
        code=code,
        title=title,
        model_id="",
        locale="",
        weight=0.0,
        status=SchemaExceptionStatus.REQUESTED,
    )


class SchemaExceptionRule(Protocol):
    """A rule a schema exception must pass. Check returns its problems, or none."""

    def check(self, item: SchemaException) -> list[str]: ...


@dataclass
class SchemaExceptionRequiredCodeRule:
    message: str

    def check(self, item: SchemaException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaExceptionCodeLengthRule:
    max_length: int

    def check(self, item: SchemaException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaExceptionRequiredTitleRule:
    message: str

    def check(self, item: SchemaException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaExceptionValidator:
    """Runs every rule of a schema exception."""

    rules: list[SchemaExceptionRule]

    def validate(self, item: SchemaException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_exception_validator() -> SchemaExceptionValidator:
    return SchemaExceptionValidator(
        rules=[SchemaExceptionRequiredCodeRule(message="schema exception needs a value"), SchemaExceptionCodeLengthRule(max_length=32), SchemaExceptionRequiredTitleRule(message="schema exception needs this field")],
    )


class SchemaExceptionStep(Protocol):
    """One step of the schema exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaException, value: float) -> float: ...


@dataclass
class PercentSchemaExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSchemaExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleSchemaExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: SchemaException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSchemaExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSchemaExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaExceptionEngine:
    """Runs the schema exception steps in order and keeps a trace of each."""

    steps: list[SchemaExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SchemaException) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schema_exception_engine() -> SchemaExceptionEngine:
    return SchemaExceptionEngine(
        steps=[PercentSchemaExceptionAdjuster(percent=-5.5), TieredSchemaExceptionAdjuster(bounds=[205.0, 1488.0, 2658.0], rates=[0.94, 1.14, 1.04]), LocaleSchemaExceptionAdjuster(factors={"east": 1.0, "north": 0.71, "west": 1.08}), MinimumSchemaExceptionAdjuster(minimum=43.9), RoundingSchemaExceptionAdjuster(step=0.25)],
        trace=[],
        floor=3.6,
        ceiling=73811.8,
    )


@dataclass
class SchemaExceptionReport:
    """Totals of schema exceptions by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_schema_exception_report(title: str, items: list[SchemaException], clock: Clock) -> SchemaExceptionReport:
    groups: dict[str, list[SchemaException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SchemaExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schema_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_schema_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_schema_exception_code(code: str) -> str:
    """Puts a schema exception code in its canonical SE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SE-"):
        return clean
    return f"SE-{clean.replace(' ', '-')}"


def schema_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
