"""Pending mapping exceptions: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.assignment.default_throttle_bundle import (
    DefaultThrottleBundle,
    default_throttle_bundle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingMappingExceptionStatus(StrEnum):
    """Where a pending mapping exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingMappingException:
    """A pending mapping exception. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    margin: float
    description: str
    locale: str
    null_ratio: float
    currency: str
    timezone: str
    status: PendingMappingExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMappingExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingMappingExceptionStatus) -> bool:
        match self.status:
            case PendingMappingExceptionStatus.CREATED:
                match next_:
                    case PendingMappingExceptionStatus.PUBLISHED | PendingMappingExceptionStatus.RETIRED:
                        return True
                return False
            case PendingMappingExceptionStatus.VALIDATED:
                match next_:
                    case PendingMappingExceptionStatus.PUBLISHED | PendingMappingExceptionStatus.RETIRED:
                        return True
                return False
            case PendingMappingExceptionStatus.PUBLISHED:
                return next_ == PendingMappingExceptionStatus.RETIRED
        return False

    def move_to(self, next_: PendingMappingExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending mapping exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending mapping exception'} {self.code}"

    def effective_total(self) -> float:
        return round(self.null_ratio - self.margin, 2)

    def copy(self) -> PendingMappingException:
        return PendingMappingException(
            code=self.code,
            name=self.name,
            visible=self.visible,
            margin=self.margin,
            description=self.description,
            locale=self.locale,
            null_ratio=self.null_ratio,
            currency=self.currency,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_mapping_exception(code: str, name: str) -> PendingMappingException:
    """Starts a pending mapping exception in status created."""
    return PendingMappingException(
        code=code,
        name=name,
        visible=False,
        margin=0.0,
        description="",
        locale="",
        null_ratio=0.0,
        currency="",
        timezone="",
        status=PendingMappingExceptionStatus.CREATED,
    )


class PendingMappingExceptionRule(Protocol):
    """A rule a pending mapping exception must pass. Check returns its problems, or none."""

    def check(self, item: PendingMappingException) -> list[str]: ...


@dataclass
class PendingMappingExceptionDescriptionLengthRule:
    max_length: int

    def check(self, item: PendingMappingException) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMappingExceptionNameLengthRule:
    max_length: int

    def check(self, item: PendingMappingException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMappingExceptionVisibleGuardRule:
    limit: float

    def check(self, item: PendingMappingException) -> list[str]:
        if item.visible and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while visible"]
        return []


@dataclass
class PendingMappingExceptionMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingMappingException) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingMappingExceptionValidator:
    """Runs every rule of a pending mapping exception."""

    rules: list[PendingMappingExceptionRule]

    def validate(self, item: PendingMappingException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingMappingException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMappingException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_mapping_exception_validator() -> PendingMappingExceptionValidator:
    return PendingMappingExceptionValidator(
        rules=[PendingMappingExceptionDescriptionLengthRule(max_length=255), PendingMappingExceptionNameLengthRule(max_length=86400), PendingMappingExceptionVisibleGuardRule(limit=3.9), PendingMappingExceptionMarginRangeRule(min=6.5, max=2576.4)],
    )


class PendingMappingExceptionAdjuster(Protocol):
    """One step of the pending mapping exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingMappingException, value: float) -> float: ...


@dataclass
class LocalePendingMappingExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PendingMappingException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingMappingExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingMappingException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingMappingExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingMappingException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingMappingExceptionEngine:
    """Runs the pending mapping exception steps in order and keeps a trace of each."""

    steps: list[PendingMappingExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingMappingException) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingMappingException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_mapping_exception_engine() -> PendingMappingExceptionEngine:
    return PendingMappingExceptionEngine(
        steps=[LocalePendingMappingExceptionAdjuster(factors={"west": 1.38, "online": 0.75}), CapPendingMappingExceptionAdjuster(cap=10179.0), MinimumPendingMappingExceptionAdjuster(minimum=47.1)],
        trace=[],
        floor=1.7,
        ceiling=79858.1,
    )


@dataclass
class PendingMappingExceptionReport:
    """Totals of pending mapping exceptions by locale."""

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


def build_pending_mapping_exception_report(
    title: str,
    items: list[PendingMappingException],
    clock: Clock,
) -> PendingMappingExceptionReport:
    groups: dict[str, list[PendingMappingException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingMappingException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return PendingMappingExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_mapping_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_mapping_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_mapping_exception(score: float) -> str:
    """Names the band a pending mapping exception score falls in."""
    if score < 17.2:
        return "high"
    if score < 44.5:
        return "ok"
    if score < 97.5:
        return "critical"
    if score < 98.7:
        return "minimal"
    return "watch"


def summarize_default_throttle_bundles_for_exception(items: list[DefaultThrottleBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_pending_mapping_exceptions_from_bundle(
    items: list[DefaultThrottleBundle],
) -> list[PendingMappingException]:
    out: list[PendingMappingException] = []
    for item in items:
        derived = new_pending_mapping_exception(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_pending_mapping_exception(item: PendingMappingException) -> float:
    return default_throttle_bundle_weight(2, True)
