"""Cache entry reviews: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.seasonal_measure_budget.primary_measure_cycle import (
    normalize_primary_measure_cycle_code,
)
from acme_data.domains.semantic.measure.seasonal_measure_budget.scheduled_measure_budget import (
    ScheduledMeasureBudget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryReviewStatus(StrEnum):
    """Where a cache entry review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryReview:
    """A cache entry review as the cache entry team keeps it."""

    code: str
    label: str
    capacity: int
    updated_at: int
    notes: str
    external_ref: str
    status: CacheEntryReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryReviewStatus) -> bool:
        match self.status:
            case CacheEntryReviewStatus.CREATED:
                return next_ == CacheEntryReviewStatus.PUBLISHED
            case CacheEntryReviewStatus.VALIDATED:
                match next_:
                    case CacheEntryReviewStatus.PUBLISHED:
                        return True
                return False
            case CacheEntryReviewStatus.PUBLISHED:
                return next_ == CacheEntryReviewStatus.RETIRED
        return False

    def move_to(self, next_: CacheEntryReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.updated_at) + float(self.capacity), 2)

    def copy(self) -> CacheEntryReview:
        return CacheEntryReview(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            updated_at=self.updated_at,
            notes=self.notes,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cache_entry_review(code: str, label: str) -> CacheEntryReview:
    """Starts a cache entry review in status created."""
    return CacheEntryReview(
        code=code,
        label=label,
        capacity=0,
        updated_at=0,
        notes="",
        external_ref="",
        status=CacheEntryReviewStatus.CREATED,
    )


class CacheEntryReviewRule(Protocol):
    """A rule a cache entry review must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryReview) -> list[str]: ...


@dataclass
class CacheEntryReviewRequiredNotesRule:
    message: str

    def check(self, item: CacheEntryReview) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryReviewNotesLengthRule:
    max_length: int

    def check(self, item: CacheEntryReview) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryReviewCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryReviewCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryReviewLabelLengthRule:
    max_length: int

    def check(self, item: CacheEntryReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryReviewValidator:
    """Runs every rule of a cache entry review."""

    rules: list[CacheEntryReviewRule]

    def validate(self, item: CacheEntryReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_review_validator() -> CacheEntryReviewValidator:
    return CacheEntryReviewValidator(
        rules=[CacheEntryReviewRequiredNotesRule(message="cache entry review needs a value"), CacheEntryReviewNotesLengthRule(max_length=64), CacheEntryReviewCodePrefixRule(prefix="OPS"), CacheEntryReviewCodeLengthRule(max_length=80), CacheEntryReviewLabelLengthRule(max_length=80)],
    )


class CacheEntryReviewStep(Protocol):
    """One step of the cache entry review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryReview, value: float) -> float: ...


@dataclass
class MinimumCacheEntryReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelCacheEntryReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CacheEntryReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCacheEntryReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCacheEntryReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryReviewEngine:
    """Runs the cache entry review steps in order and keeps a trace of each."""

    steps: list[CacheEntryReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryReview) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_review_engine(flags: Registry) -> CacheEntryReviewEngine:
    return CacheEntryReviewEngine(
        steps=[MinimumCacheEntryReviewAdjuster(minimum=30.1), LabelCacheEntryReviewAdjuster(factors={"online": 1.23}), RoundingCacheEntryReviewAdjuster(step=1.0), FlaggedCacheEntryReviewAdjuster(flags=flags, flag="cache-entry-review-batched", percent=5.4)],
        trace=[],
        floor=0.2,
        ceiling=22413.7,
    )


@dataclass
class CacheEntryReviewReport:
    """Totals of cache entry reviews by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_cache_entry_review_report(
    title: str,
    items: list[CacheEntryReview],
    clock: Clock,
) -> CacheEntryReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return CacheEntryReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_cache_entry_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cache_entry_review(score: float) -> str:
    """Names the band a cache entry review score falls in."""
    if score < 7.9:
        return "critical"
    if score < 35.0:
        return "high"
    if score < 83.9:
        return "medium"
    return "elevated"


def summarize_scheduled_measure_budgets_for_review(items: list[ScheduledMeasureBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_cache_entry_reviews_from_budget(items: list[ScheduledMeasureBudget]) -> list[CacheEntryReview]:
    out: list[CacheEntryReview] = []
    for item in items:
        derived = new_cache_entry_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_cache_entry_review(item: CacheEntryReview) -> str:
    return normalize_primary_measure_cycle_code(item.code)
