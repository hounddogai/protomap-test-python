"""Connector segments: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorSegmentStatus(StrEnum):
    """Where a connector segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConnectorSegment:
    """A connector segment. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    attributes: dict[str, str]
    column: str
    sequence: int
    grace_days: int
    ends_at: int
    version: int
    segment: str
    job_id: str
    status: ConnectorSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConnectorSegmentStatus) -> bool:
        match self.status:
            case ConnectorSegmentStatus.OPEN:
                return next_ == ConnectorSegmentStatus.IN_REVIEW or next_ == ConnectorSegmentStatus.ARCHIVED
            case ConnectorSegmentStatus.IN_REVIEW:
                match next_:
                    case ConnectorSegmentStatus.RESOLVED | ConnectorSegmentStatus.REOPENED:
                        return True
                return False
            case ConnectorSegmentStatus.RESOLVED:
                match next_:
                    case ConnectorSegmentStatus.REOPENED | ConnectorSegmentStatus.ARCHIVED:
                        return True
                return False
            case ConnectorSegmentStatus.REOPENED:
                match next_:
                    case ConnectorSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.ends_at) - float(self.capacity), 2)

    def copy(self) -> ConnectorSegment:
        return ConnectorSegment(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            attributes=self.attributes,
            column=self.column,
            sequence=self.sequence,
            grace_days=self.grace_days,
            ends_at=self.ends_at,
            version=self.version,
            segment=self.segment,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_connector_segment(code: str, title: str) -> ConnectorSegment:
    """Starts a connector segment in status open."""
    return ConnectorSegment(
        code=code,
        title=title,
        capacity=0,
        attributes={},
        column="",
        sequence=0,
        grace_days=0,
        ends_at=0,
        version=0,
        segment="",
        job_id="",
        status=ConnectorSegmentStatus.OPEN,
    )


class ConnectorSegmentRule(Protocol):
    """A rule a connector segment must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorSegment) -> list[str]: ...


@dataclass
class ConnectorSegmentTitleLengthRule:
    max_length: int

    def check(self, item: ConnectorSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorSegmentEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorSegment) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ConnectorSegmentCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorSegment) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ConnectorSegmentValidator:
    """Runs every rule of a connector segment."""

    rules: list[ConnectorSegmentRule]

    def validate(self, item: ConnectorSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_segment_validator() -> ConnectorSegmentValidator:
    return ConnectorSegmentValidator(
        rules=[ConnectorSegmentTitleLengthRule(max_length=86400), ConnectorSegmentEndsAtRangeRule(min=120, max=3600), ConnectorSegmentCapacityRangeRule(min=32, max=80)],
    )


@dataclass
class ConnectorSegmentReport:
    """Totals of connector segments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_connector_segment_report(
    title: str,
    items: list[ConnectorSegment],
    clock: Clock,
) -> ConnectorSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_connector_segment_code(code: str) -> str:
    """Puts a connector segment code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def connector_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def connector_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
