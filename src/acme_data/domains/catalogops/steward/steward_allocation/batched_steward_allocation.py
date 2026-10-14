"""Batched steward allocations: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_notice.glossary_term_override import (
    classify_glossary_term_override,
)
from acme_data.domains.catalogops.glossary_term.term_notice.legacy_glossary_term_notice import (
    LegacyGlossaryTermNotice,
)
from acme_data.domains.catalogops.steward.adjustment.capped_steward_review import CappedStewardReview
from acme_data.domains.catalogops.steward.adjustment.steward_profile import steward_profile_weight
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class BatchedStewardAllocationStatus(StrEnum):
    """Where a batched steward allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedStewardAllocation:
    """The record of a batched steward allocation and its current status."""

    code: str
    name: str
    accuracy: float
    segment: str
    window_days: int
    country: str
    label: str
    priority: int
    row_count: int
    status: BatchedStewardAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStewardAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedStewardAllocationStatus) -> bool:
        match self.status:
            case BatchedStewardAllocationStatus.REQUESTED:
                return next_ == BatchedStewardAllocationStatus.REVOKED
            case BatchedStewardAllocationStatus.GRANTED:
                match next_:
                    case BatchedStewardAllocationStatus.EXPIRED:
                        return True
                return False
            case BatchedStewardAllocationStatus.REVOKED:
                match next_:
                    case BatchedStewardAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedStewardAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched steward allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched steward allocation'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.window_days) + self.accuracy, 2)

    def copy(self) -> BatchedStewardAllocation:
        return BatchedStewardAllocation(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            segment=self.segment,
            window_days=self.window_days,
            country=self.country,
            label=self.label,
            priority=self.priority,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_steward_allocation(code: str, name: str) -> BatchedStewardAllocation:
    """Starts a batched steward allocation in status requested."""
    return BatchedStewardAllocation(
        code=code,
        name=name,
        accuracy=0.0,
        segment="",
        window_days=0,
        country="",
        label="",
        priority=0,
        row_count=0,
        status=BatchedStewardAllocationStatus.REQUESTED,
    )


class BatchedStewardAllocationRule(Protocol):
    """A rule a batched steward allocation must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStewardAllocation) -> list[str]: ...


@dataclass
class BatchedStewardAllocationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedStewardAllocation) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class BatchedStewardAllocationNameLengthRule:
    max_length: int

    def check(self, item: BatchedStewardAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardAllocationCountryLengthRule:
    max_length: int

    def check(self, item: BatchedStewardAllocation) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardAllocationValidator:
    """Runs every rule of a batched steward allocation."""

    rules: list[BatchedStewardAllocationRule]

    def validate(self, item: BatchedStewardAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStewardAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStewardAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_steward_allocation_validator() -> BatchedStewardAllocationValidator:
    return BatchedStewardAllocationValidator(
        rules=[BatchedStewardAllocationAccuracyRangeRule(min=3.7, max=1663.6), BatchedStewardAllocationNameLengthRule(max_length=80), BatchedStewardAllocationCountryLengthRule(max_length=3600)],
    )


class BatchedStewardAllocationAdjuster(Protocol):
    """One step of the batched steward allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedStewardAllocation, value: float) -> float: ...


@dataclass
class TieredBatchedStewardAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedStewardAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedStewardAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedStewardAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedStewardAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedStewardAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedStewardAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedStewardAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedStewardAllocationEngine:
    """Runs the batched steward allocation steps in order and keeps a trace of each."""

    steps: list[BatchedStewardAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedStewardAllocation) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[BatchedStewardAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_steward_allocation_engine() -> BatchedStewardAllocationEngine:
    return BatchedStewardAllocationEngine(
        steps=[TieredBatchedStewardAllocationAdjuster(bounds=[678.0, 6305.0, 7334.0, 9955.0], rates=[1.1, 1.07, 1.14, 0.82]), MinimumBatchedStewardAllocationAdjuster(minimum=16.2), PercentBatchedStewardAllocationAdjuster(percent=-14.0), RoundingBatchedStewardAllocationAdjuster(step=0.25)],
        trace=[],
        floor=4.3,
        ceiling=69569.2,
    )


@dataclass
class BatchedStewardAllocationView:
    """How screens and exports show a batched steward allocation."""

    code: str
    name: str
    accuracy: str
    segment: str
    window_days_text: str
    country: str
    label: str
    priority_text: str
    row_count_text: str
    status_label: str


def to_batched_steward_allocation_view(item: BatchedStewardAllocation) -> BatchedStewardAllocationView:
    return BatchedStewardAllocationView(
        code=item.code,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        segment=item.segment,
        window_days_text=str(item.window_days),
        country=item.country,
        label=truncate(item.label, 80),
        priority_text=str(item.priority),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_batched_steward_allocation_views(
    items: list[BatchedStewardAllocation],
) -> list[BatchedStewardAllocationView]:
    views: list[BatchedStewardAllocationView] = []
    for item in items:
        views.append(to_batched_steward_allocation_view(item))
    return views


def sum_batched_steward_allocation_view(view: BatchedStewardAllocationView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_window_days = int(view.window_days_text)
    parsed_priority = int(view.priority_text)
    return parsed_accuracy + float(parsed_window_days) + float(parsed_priority)


def classify_batched_steward_allocation(score: float) -> str:
    """Names the band a batched steward allocation score falls in."""
    if score < 14.7:
        return "elevated"
    if score < 25.4:
        return "low"
    if score < 26.3:
        return "critical"
    return "high"


def batched_steward_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_legacy_glossary_term_notices_for_allocation(
    items: list[LegacyGlossaryTermNotice],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_batched_steward_allocations_from_notice(
    items: list[LegacyGlossaryTermNotice],
) -> list[BatchedStewardAllocation]:
    out: list[BatchedStewardAllocation] = []
    for item in items:
        derived = new_batched_steward_allocation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_batched_steward_allocation(item: BatchedStewardAllocation) -> str:
    return classify_glossary_term_override(item.net_value())


def summarize_capped_steward_reviews_for_allocation(items: list[CappedStewardReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_batched_steward_allocations_from_review(
    items: list[CappedStewardReview],
) -> list[BatchedStewardAllocation]:
    out: list[BatchedStewardAllocation] = []
    for item in items:
        derived = new_batched_steward_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_batched_steward_allocation(item: BatchedStewardAllocation) -> float:
    return steward_profile_weight(4, True)
