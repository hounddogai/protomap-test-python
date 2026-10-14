"""Regional measure overrides: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalMeasureOverrideStatus(StrEnum):
    """Where a regional measure override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalMeasureOverride:
    """One regional measure override, with what the planners need to act on it."""

    code: str
    name: str
    attempts: int
    maximum: float
    grace_days: int
    cost: float
    tags: list[str]
    weight: float
    currency: str
    sequence: int
    amount: float
    status: RegionalMeasureOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMeasureOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalMeasureOverrideStatus) -> bool:
        match self.status:
            case RegionalMeasureOverrideStatus.REQUESTED:
                return next_ == RegionalMeasureOverrideStatus.REVOKED or next_ == RegionalMeasureOverrideStatus.EXPIRED
            case RegionalMeasureOverrideStatus.GRANTED:
                return next_ == RegionalMeasureOverrideStatus.REVOKED or next_ == RegionalMeasureOverrideStatus.EXPIRED
            case RegionalMeasureOverrideStatus.REVOKED:
                return next_ == RegionalMeasureOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalMeasureOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional measure override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.sequence) - self.weight, 2)

    def copy(self) -> RegionalMeasureOverride:
        return RegionalMeasureOverride(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            maximum=self.maximum,
            grace_days=self.grace_days,
            cost=self.cost,
            tags=self.tags,
            weight=self.weight,
            currency=self.currency,
            sequence=self.sequence,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_measure_override(code: str, name: str) -> RegionalMeasureOverride:
    """Starts a regional measure override in status requested."""
    return RegionalMeasureOverride(
        code=code,
        name=name,
        attempts=0,
        maximum=0.0,
        grace_days=0,
        cost=0.0,
        tags=[],
        weight=0.0,
        currency="",
        sequence=0,
        amount=0.0,
        status=RegionalMeasureOverrideStatus.REQUESTED,
    )


class RegionalMeasureOverrideRule(Protocol):
    """A rule a regional measure override must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMeasureOverride) -> list[str]: ...


@dataclass
class RegionalMeasureOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMeasureOverride) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalMeasureOverrideCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMeasureOverride) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMeasureOverrideMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMeasureOverride) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RegionalMeasureOverrideRequiredCurrencyRule:
    message: str

    def check(self, item: RegionalMeasureOverride) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureOverrideValidator:
    """Runs every rule of a regional measure override."""

    rules: list[RegionalMeasureOverrideRule]

    def validate(self, item: RegionalMeasureOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMeasureOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMeasureOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_measure_override_validator() -> RegionalMeasureOverrideValidator:
    return RegionalMeasureOverrideValidator(
        rules=[RegionalMeasureOverrideAttemptsRangeRule(min=1000, max=86400), RegionalMeasureOverrideCostRangeRule(min=5.3, max=4698.4), RegionalMeasureOverrideMaximumRangeRule(min=7.6, max=1927.8), RegionalMeasureOverrideRequiredCurrencyRule(message="regional measure override needs this field")],
    )


class RegionalMeasureOverrideModifier(Protocol):
    """One step of the regional measure override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMeasureOverride, value: float) -> float: ...


@dataclass
class RegionalMeasureOverrideAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RegionalMeasureOverride, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumRegionalMeasureOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalMeasureOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalMeasureOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMeasureOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalMeasureOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMeasureOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalMeasureOverrideEngine:
    """Runs the regional measure override steps in order and keeps a trace of each."""

    steps: list[RegionalMeasureOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalMeasureOverride) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMeasureOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_measure_override_engine() -> RegionalMeasureOverrideEngine:
    return RegionalMeasureOverrideEngine(
        steps=[RegionalMeasureOverrideAttemptsOffsetAdjuster(weight=0.35), MinimumRegionalMeasureOverrideAdjuster(minimum=1.1), RoundingRegionalMeasureOverrideAdjuster(step=0.5), CapRegionalMeasureOverrideAdjuster(cap=48544.0)],
        trace=[],
        floor=2.7,
        ceiling=45067.2,
    )


@dataclass
class RegionalMeasureOverrideReport:
    """Totals of regional measure overrides by name."""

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


def build_regional_measure_override_report(
    title: str,
    items: list[RegionalMeasureOverride],
    clock: Clock,
) -> RegionalMeasureOverrideReport:
    groups: dict[str, list[RegionalMeasureOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalMeasureOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RegionalMeasureOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_measure_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_regional_measure_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_measure_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def regional_measure_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57301.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57301.0:
            break
        spent += amount
        accepted += 1
    return accepted
