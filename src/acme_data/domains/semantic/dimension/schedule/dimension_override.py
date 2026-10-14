"""Dimension overrides: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionOverrideStatus(StrEnum):
    """Where a dimension override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DimensionOverride:
    """A dimension override. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    rate: float
    external_ref: str
    owner_team: str
    duration_minutes: int
    status: DimensionOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DimensionOverrideStatus) -> bool:
        match self.status:
            case DimensionOverrideStatus.OPEN:
                match next_:
                    case DimensionOverrideStatus.REOPENED:
                        return True
                return False
            case DimensionOverrideStatus.IN_REVIEW:
                match next_:
                    case DimensionOverrideStatus.RESOLVED | DimensionOverrideStatus.ARCHIVED:
                        return True
                return False
            case DimensionOverrideStatus.RESOLVED:
                return next_ == DimensionOverrideStatus.ARCHIVED
            case DimensionOverrideStatus.REOPENED:
                match next_:
                    case DimensionOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.retries), 2)

    def copy(self) -> DimensionOverride:
        return DimensionOverride(
            code=self.code,
            name=self.name,
            retries=self.retries,
            rate=self.rate,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_dimension_override(code: str, name: str) -> DimensionOverride:
    """Starts a dimension override in status open."""
    return DimensionOverride(
        code=code,
        name=name,
        retries=0,
        rate=0.0,
        external_ref="",
        owner_team="",
        duration_minutes=0,
        status=DimensionOverrideStatus.OPEN,
    )


class DimensionOverrideRule(Protocol):
    """A rule a dimension override must pass. Check returns its problems, or none."""

    def check(self, item: DimensionOverride) -> list[str]: ...


@dataclass
class DimensionOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DimensionOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class DimensionOverrideRequiredCodeRule:
    message: str

    def check(self, item: DimensionOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionOverrideRequiredNameRule:
    message: str

    def check(self, item: DimensionOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionOverrideExternalRefLengthRule:
    max_length: int

    def check(self, item: DimensionOverride) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionOverrideCodePrefixRule:
    prefix: str

    def check(self, item: DimensionOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionOverrideValidator:
    """Runs every rule of a dimension override."""

    rules: list[DimensionOverrideRule]

    def validate(self, item: DimensionOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_override_validator() -> DimensionOverrideValidator:
    return DimensionOverrideValidator(
        rules=[DimensionOverrideAllowedCodeRule(allowed=[]), DimensionOverrideRequiredCodeRule(message="dimension override needs this field"), DimensionOverrideRequiredNameRule(message="dimension override needs an entry"), DimensionOverrideExternalRefLengthRule(max_length=255), DimensionOverrideCodePrefixRule(prefix="Q")],
    )


class DimensionOverrideModifier(Protocol):
    """One step of the dimension override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionOverride, value: float) -> float: ...


@dataclass
class PercentDimensionOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDimensionOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamDimensionOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DimensionOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DimensionOverrideRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DimensionOverride, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class CapDimensionOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DimensionOverrideEngine:
    """Runs the dimension override steps in order and keeps a trace of each."""

    steps: list[DimensionOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionOverride) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[DimensionOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_override_engine() -> DimensionOverrideEngine:
    return DimensionOverrideEngine(
        steps=[PercentDimensionOverrideAdjuster(percent=10.8), RoundingDimensionOverrideAdjuster(step=0.1), OwnerTeamDimensionOverrideAdjuster(factors={"online": 0.97}), DimensionOverrideRetriesOffsetAdjuster(weight=1.61), CapDimensionOverrideAdjuster(cap=24845.0)],
        trace=[],
        floor=0.1,
        ceiling=71198.4,
    )


@dataclass
class DimensionOverrideReport:
    """Totals of dimension overrides by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_dimension_override_report(
    title: str,
    items: list[DimensionOverride],
    clock: Clock,
) -> DimensionOverrideReport:
    groups: dict[str, list[DimensionOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return DimensionOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19397.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19397.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_dimension_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_dimension_override(score: float) -> str:
    """Names the band a dimension override score falls in."""
    if score < 3.3:
        return "watch"
    if score < 33.1:
        return "high"
    if score < 59.3:
        return "medium"
    if score < 66.3:
        return "critical"
    return "elevated"
