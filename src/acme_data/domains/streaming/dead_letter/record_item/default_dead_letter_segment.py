"""Default dead letter segments: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDeadLetterSegmentStatus(StrEnum):
    """Where a default dead letter segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultDeadLetterSegment:
    """A default dead letter segment. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    schema_version: int
    updated_at: int
    weight: float
    status: DefaultDeadLetterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeadLetterSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeadLetterSegmentStatus) -> bool:
        match self.status:
            case DefaultDeadLetterSegmentStatus.PLANNED:
                match next_:
                    case DefaultDeadLetterSegmentStatus.COMPLETED | DefaultDeadLetterSegmentStatus.CANCELLED:
                        return True
                return False
            case DefaultDeadLetterSegmentStatus.SCHEDULED:
                match next_:
                    case DefaultDeadLetterSegmentStatus.IN_PROGRESS | DefaultDeadLetterSegmentStatus.CANCELLED:
                        return True
                return False
            case DefaultDeadLetterSegmentStatus.IN_PROGRESS:
                return next_ == DefaultDeadLetterSegmentStatus.COMPLETED
            case DefaultDeadLetterSegmentStatus.COMPLETED:
                match next_:
                    case DefaultDeadLetterSegmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDeadLetterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dead letter segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.updated_at) + self.weight, 2)

    def copy(self) -> DefaultDeadLetterSegment:
        return DefaultDeadLetterSegment(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_dead_letter_segment(code: str, title: str) -> DefaultDeadLetterSegment:
    """Starts a default dead letter segment in status planned."""
    return DefaultDeadLetterSegment(
        code=code,
        title=title,
        owner_id="",
        schema_version=0,
        updated_at=0,
        weight=0.0,
        status=DefaultDeadLetterSegmentStatus.PLANNED,
    )


class DefaultDeadLetterSegmentRule(Protocol):
    """A rule a default dead letter segment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeadLetterSegment) -> list[str]: ...


@dataclass
class DefaultDeadLetterSegmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterSegment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterSegmentWeightRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDeadLetterSegment) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class DefaultDeadLetterSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultDeadLetterSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class DefaultDeadLetterSegmentValidator:
    """Runs every rule of a default dead letter segment."""

    rules: list[DefaultDeadLetterSegmentRule]

    def validate(self, item: DefaultDeadLetterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDeadLetterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeadLetterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dead_letter_segment_validator() -> DefaultDeadLetterSegmentValidator:
    return DefaultDeadLetterSegmentValidator(
        rules=[DefaultDeadLetterSegmentOwnerIdLengthRule(max_length=86400), DefaultDeadLetterSegmentWeightRangeRule(min=9.7, max=4898.4), DefaultDeadLetterSegmentAllowedCodeRule(allowed=["global"])],
    )


@dataclass
class DefaultDeadLetterSegmentView:
    """How screens and exports show a default dead letter segment."""

    code: str
    title: str
    owner_id: str
    schema_version: str
    updated_at_text: str
    weight: str
    status_label: str


def to_default_dead_letter_segment_view(item: DefaultDeadLetterSegment) -> DefaultDeadLetterSegmentView:
    return DefaultDeadLetterSegmentView(
        code=item.code,
        title=item.title,
        owner_id=item.owner_id,
        schema_version=str(item.schema_version),
        updated_at_text=str(item.updated_at),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_dead_letter_segment_views(
    items: list[DefaultDeadLetterSegment],
) -> list[DefaultDeadLetterSegmentView]:
    views: list[DefaultDeadLetterSegmentView] = []
    for item in items:
        views.append(to_default_dead_letter_segment_view(item))
    return views


def sum_default_dead_letter_segment_view(view: DefaultDeadLetterSegmentView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_updated_at = int(view.updated_at_text)
    parsed_weight = float(view.weight)
    return float(parsed_schema_version) + float(parsed_updated_at) + parsed_weight


@dataclass
class DefaultDeadLetterSegmentReport:
    """Totals of default dead letter segments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_dead_letter_segment_report(
    title: str,
    items: list[DefaultDeadLetterSegment],
    clock: Clock,
) -> DefaultDeadLetterSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultDeadLetterSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_dead_letter_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_dead_letter_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def default_dead_letter_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
