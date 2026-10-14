"""Batched purpose segments: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedPurposeSegmentStatus(StrEnum):
    """Where a batched purpose segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedPurposeSegment:
    """One batched purpose segment, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    priority: int
    active: bool
    category: str
    status: BatchedPurposeSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPurposeSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedPurposeSegmentStatus) -> bool:
        match self.status:
            case BatchedPurposeSegmentStatus.PROPOSED:
                return next_ == BatchedPurposeSegmentStatus.WITHDRAWN
            case BatchedPurposeSegmentStatus.APPROVED:
                match next_:
                    case BatchedPurposeSegmentStatus.REJECTED:
                        return True
                return False
            case BatchedPurposeSegmentStatus.REJECTED:
                match next_:
                    case BatchedPurposeSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedPurposeSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched purpose segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched purpose segment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> BatchedPurposeSegment:
        return BatchedPurposeSegment(
            code=self.code,
            label=self.label,
            name=self.name,
            priority=self.priority,
            active=self.active,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_purpose_segment(code: str, label: str) -> BatchedPurposeSegment:
    """Starts a batched purpose segment in status proposed."""
    return BatchedPurposeSegment(
        code=code,
        label=label,
        name="",
        priority=0,
        active=False,
        category="",
        status=BatchedPurposeSegmentStatus.PROPOSED,
    )


class BatchedPurposeSegmentRule(Protocol):
    """A rule a batched purpose segment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPurposeSegment) -> list[str]: ...


@dataclass
class BatchedPurposeSegmentRequiredLabelRule:
    message: str

    def check(self, item: BatchedPurposeSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPurposeSegmentRequiredCategoryRule:
    message: str

    def check(self, item: BatchedPurposeSegment) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPurposeSegmentLabelLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeSegmentCategoryLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeSegment) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeSegmentCodeLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeSegmentRequiredNameRule:
    message: str

    def check(self, item: BatchedPurposeSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPurposeSegmentValidator:
    """Runs every rule of a batched purpose segment."""

    rules: list[BatchedPurposeSegmentRule]

    def validate(self, item: BatchedPurposeSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPurposeSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPurposeSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_purpose_segment_validator() -> BatchedPurposeSegmentValidator:
    return BatchedPurposeSegmentValidator(
        rules=[BatchedPurposeSegmentRequiredLabelRule(message="batched purpose segment needs this field"), BatchedPurposeSegmentRequiredCategoryRule(message="batched purpose segment needs this field"), BatchedPurposeSegmentLabelLengthRule(max_length=80), BatchedPurposeSegmentCategoryLengthRule(max_length=16), BatchedPurposeSegmentCodeLengthRule(max_length=1000), BatchedPurposeSegmentRequiredNameRule(message="batched purpose segment needs a value")],
    )


@dataclass
class BatchedPurposeSegmentView:
    """How screens and exports show a batched purpose segment."""

    code_text: str
    label: str
    name: str
    priority: str
    active: str
    category_text: str
    status_label: str


def to_batched_purpose_segment_view(item: BatchedPurposeSegment) -> BatchedPurposeSegmentView:
    return BatchedPurposeSegmentView(
        code_text=item.code,
        label=item.label,
        name=item.name,
        priority=str(item.priority),
        active=f"{item.active}",
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_batched_purpose_segment_views(items: list[BatchedPurposeSegment]) -> list[BatchedPurposeSegmentView]:
    views: list[BatchedPurposeSegmentView] = []
    for item in items:
        views.append(to_batched_purpose_segment_view(item))
    return views


def sum_batched_purpose_segment_view(view: BatchedPurposeSegmentView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class BatchedPurposeSegmentReport:
    """Totals of batched purpose segments by category."""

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


def build_batched_purpose_segment_report(
    title: str,
    items: list[BatchedPurposeSegment],
    clock: Clock,
) -> BatchedPurposeSegmentReport:
    groups: dict[str, list[BatchedPurposeSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedPurposeSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedPurposeSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_purpose_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def batched_purpose_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52872.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52872.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_purpose_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_purpose_segment(score: float) -> str:
    """Names the band a batched purpose segment score falls in."""
    if score < 28.9:
        return "medium"
    if score < 66.0:
        return "elevated"
    if score < 78.5:
        return "low"
    return "minimal"
