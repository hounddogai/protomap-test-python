"""Throttle ledgers: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleLedgerStatus(StrEnum):
    """Where a throttle ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleLedger:
    """The record of a throttle ledger and its current status."""

    code: str
    title: str
    ends_at: int
    job_id: str
    row_count: int
    archived: bool
    score: float
    dataset_id: str
    category: str
    capacity: int
    attributes: dict[str, str]
    status: ThrottleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleLedgerStatus) -> bool:
        match self.status:
            case ThrottleLedgerStatus.OPEN:
                match next_:
                    case ThrottleLedgerStatus.RESOLVED:
                        return True
                return False
            case ThrottleLedgerStatus.IN_REVIEW:
                match next_:
                    case ThrottleLedgerStatus.ARCHIVED:
                        return True
                return False
            case ThrottleLedgerStatus.RESOLVED:
                return next_ == ThrottleLedgerStatus.REOPENED or next_ == ThrottleLedgerStatus.ARCHIVED
            case ThrottleLedgerStatus.REOPENED:
                return next_ == ThrottleLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: ThrottleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.score + float(self.capacity), 2)

    def copy(self) -> ThrottleLedger:
        return ThrottleLedger(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            job_id=self.job_id,
            row_count=self.row_count,
            archived=self.archived,
            score=self.score,
            dataset_id=self.dataset_id,
            category=self.category,
            capacity=self.capacity,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_throttle_ledger(code: str, title: str) -> ThrottleLedger:
    """Starts a throttle ledger in status open."""
    return ThrottleLedger(
        code=code,
        title=title,
        ends_at=0,
        job_id="",
        row_count=0,
        archived=False,
        score=0.0,
        dataset_id="",
        category="",
        capacity=0,
        attributes={},
        status=ThrottleLedgerStatus.OPEN,
    )


class ThrottleLedgerRule(Protocol):
    """A rule a throttle ledger must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleLedger) -> list[str]: ...


@dataclass
class ThrottleLedgerRequiredJobIdRule:
    message: str

    def check(self, item: ThrottleLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleLedgerCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleLedger) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ThrottleLedgerRequiredTitleRule:
    message: str

    def check(self, item: ThrottleLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleLedgerValidator:
    """Runs every rule of a throttle ledger."""

    rules: list[ThrottleLedgerRule]

    def validate(self, item: ThrottleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_ledger_validator() -> ThrottleLedgerValidator:
    return ThrottleLedgerValidator(
        rules=[ThrottleLedgerRequiredJobIdRule(message="throttle ledger needs an entry"), ThrottleLedgerCapacityRangeRule(min=80, max=120), ThrottleLedgerRequiredTitleRule(message="throttle ledger needs this field")],
    )


class ThrottleLedgerStep(Protocol):
    """One step of the throttle ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleLedger, value: float) -> float: ...


@dataclass
class MinimumThrottleLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapThrottleLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredThrottleLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentThrottleLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottleLedgerEngine:
    """Runs the throttle ledger steps in order and keeps a trace of each."""

    steps: list[ThrottleLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleLedger) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ThrottleLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_ledger_engine() -> ThrottleLedgerEngine:
    return ThrottleLedgerEngine(
        steps=[MinimumThrottleLedgerAdjuster(minimum=0.2), CapThrottleLedgerAdjuster(cap=41203.0), TieredThrottleLedgerAdjuster(bounds=[2555.0, 7344.0, 9399.0], rates=[0.92, 0.95, 0.84]), PercentThrottleLedgerAdjuster(percent=-9.4)],
        trace=[],
        floor=3.7,
        ceiling=79085.4,
    )


@dataclass
class ThrottleLedgerReport:
    """Totals of throttle ledgers by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_throttle_ledger_report(title: str, items: list[ThrottleLedger], clock: Clock) -> ThrottleLedgerReport:
    groups: dict[str, list[ThrottleLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ThrottleLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_throttle_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_throttle_ledger(score: float) -> str:
    """Names the band a throttle ledger score falls in."""
    if score < 39.8:
        return "low"
    if score < 50.3:
        return "critical"
    if score < 63.0:
        return "elevated"
    return "watch"


def throttle_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
