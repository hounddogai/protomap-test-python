"""Query cost segments: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostSegmentStatus(StrEnum):
    """Where a query cost segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostSegment:
    """A query cost segment. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    updated_at: int
    column: str
    status: QueryCostSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostSegmentStatus) -> bool:
        match self.status:
            case QueryCostSegmentStatus.DRAFT:
                return next_ == QueryCostSegmentStatus.ACTIVE
            case QueryCostSegmentStatus.PENDING:
                return next_ == QueryCostSegmentStatus.SUSPENDED
            case QueryCostSegmentStatus.ACTIVE:
                match next_:
                    case QueryCostSegmentStatus.SUSPENDED | QueryCostSegmentStatus.CLOSED:
                        return True
                return False
            case QueryCostSegmentStatus.SUSPENDED:
                return next_ == QueryCostSegmentStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'query cost segment'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.maximum + float(self.updated_at), 2)

    def copy(self) -> QueryCostSegment:
        return QueryCostSegment(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            updated_at=self.updated_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_segment(code: str, title: str) -> QueryCostSegment:
    """Starts a query cost segment in status draft."""
    return QueryCostSegment(
        code=code,
        title=title,
        maximum=0.0,
        updated_at=0,
        column="",
        status=QueryCostSegmentStatus.DRAFT,
    )


class QueryCostSegmentRule(Protocol):
    """A rule a query cost segment must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostSegment) -> list[str]: ...


@dataclass
class QueryCostSegmentCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostSegmentCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostSegmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostSegment) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class QueryCostSegmentValidator:
    """Runs every rule of a query cost segment."""

    rules: list[QueryCostSegmentRule]

    def validate(self, item: QueryCostSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_segment_validator() -> QueryCostSegmentValidator:
    return QueryCostSegmentValidator(
        rules=[QueryCostSegmentCodePrefixRule(prefix="ACM"), QueryCostSegmentCodeLengthRule(max_length=1000), QueryCostSegmentMaximumRangeRule(min=4.9, max=1560.9)],
    )


@dataclass
class QueryCostSegmentReport:
    """Totals of query cost segments by title."""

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


def build_query_cost_segment_report(
    title: str,
    items: list[QueryCostSegment],
    clock: Clock,
) -> QueryCostSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_query_cost_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_query_cost_segment_code(code: str) -> str:
    """Puts a query cost segment code in its canonical QCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCS-"):
        return clean
    return f"QCS-{clean.replace(' ', '-')}"
