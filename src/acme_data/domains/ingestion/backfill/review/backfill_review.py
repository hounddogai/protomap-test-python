"""Backfill reviews: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillReviewStatus(StrEnum):
    """Where a backfill review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillReview:
    """A backfill review as the backfill team keeps it."""

    code: str
    label: str
    category: str
    threshold: float
    summary: str
    batch_size: int
    timezone: str
    contact_email: str
    partition: str
    status: BackfillReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillReviewStatus) -> bool:
        match self.status:
            case BackfillReviewStatus.PLANNED:
                match next_:
                    case BackfillReviewStatus.SCHEDULED | BackfillReviewStatus.CANCELLED:
                        return True
                return False
            case BackfillReviewStatus.SCHEDULED:
                return next_ == BackfillReviewStatus.COMPLETED
            case BackfillReviewStatus.IN_PROGRESS:
                return next_ == BackfillReviewStatus.COMPLETED or next_ == BackfillReviewStatus.CANCELLED
            case BackfillReviewStatus.COMPLETED:
                return next_ == BackfillReviewStatus.CANCELLED
        return False

    def move_to(self, next_: BackfillReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.batch_size) + self.threshold, 2)

    def copy(self) -> BackfillReview:
        return BackfillReview(
            code=self.code,
            label=self.label,
            category=self.category,
            threshold=self.threshold,
            summary=self.summary,
            batch_size=self.batch_size,
            timezone=self.timezone,
            contact_email=self.contact_email,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_backfill_review(code: str, label: str) -> BackfillReview:
    """Starts a backfill review in status planned."""
    return BackfillReview(
        code=code,
        label=label,
        category="",
        threshold=0.0,
        summary="",
        batch_size=0,
        timezone="",
        contact_email="",
        partition="",
        status=BackfillReviewStatus.PLANNED,
    )


class BackfillReviewRule(Protocol):
    """A rule a backfill review must pass. Check returns its problems, or none."""

    def check(self, item: BackfillReview) -> list[str]: ...


@dataclass
class BackfillReviewCodeLengthRule:
    max_length: int

    def check(self, item: BackfillReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillReviewRequiredCodeRule:
    message: str

    def check(self, item: BackfillReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillReviewCategoryLengthRule:
    max_length: int

    def check(self, item: BackfillReview) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillReviewThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BackfillReview) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillReviewValidator:
    """Runs every rule of a backfill review."""

    rules: list[BackfillReviewRule]

    def validate(self, item: BackfillReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_review_validator() -> BackfillReviewValidator:
    return BackfillReviewValidator(
        rules=[BackfillReviewCodeLengthRule(max_length=120), BackfillReviewRequiredCodeRule(message="backfill review needs an entry"), BackfillReviewCategoryLengthRule(max_length=255), BackfillReviewThresholdRangeRule(min=5.2, max=1520.4)],
    )


class BackfillReviewAdjuster(Protocol):
    """One step of the backfill review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillReview, value: float) -> float: ...


@dataclass
class CategoryBackfillReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: BackfillReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBackfillReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBackfillReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBackfillReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BackfillReviewEngine:
    """Runs the backfill review steps in order and keeps a trace of each."""

    steps: list[BackfillReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BackfillReview) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[BackfillReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_backfill_review_engine() -> BackfillReviewEngine:
    return BackfillReviewEngine(
        steps=[CategoryBackfillReviewAdjuster(factors={"retail": 0.97, "central": 1.07, "north": 1.09}), TieredBackfillReviewAdjuster(bounds=[3281.0, 5922.0, 6520.0], rates=[1.01, 1.06, 1.13]), PercentBackfillReviewAdjuster(percent=19.4), MinimumBackfillReviewAdjuster(minimum=9.7)],
        trace=[],
        floor=0.1,
        ceiling=79743.5,
    )


@dataclass
class BackfillReviewReport:
    """Totals of backfill reviews by category."""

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


def build_backfill_review_report(title: str, items: list[BackfillReview], clock: Clock) -> BackfillReviewReport:
    groups: dict[str, list[BackfillReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return BackfillReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_backfill_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_backfill_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_backfill_review_code(code: str) -> str:
    """Puts a backfill review code in its canonical BR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BR-"):
        return clean
    return f"BR-{clean.replace(' ', '-')}"
