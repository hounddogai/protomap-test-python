"""Adaptive dimension segments: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.budget.adaptive_query_plan_policy import (
    AdaptiveQueryPlanPolicy,
    classify_adaptive_query_plan_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveDimensionSegmentStatus(StrEnum):
    """Where a adaptive dimension segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveDimensionSegment:
    """A adaptive dimension segment. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    ends_at: int
    cost: float
    attributes: dict[str, str]
    column: str
    score: float
    status: AdaptiveDimensionSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDimensionSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDimensionSegmentStatus) -> bool:
        match self.status:
            case AdaptiveDimensionSegmentStatus.DRAFT:
                match next_:
                    case AdaptiveDimensionSegmentStatus.CLOSED:
                        return True
                return False
            case AdaptiveDimensionSegmentStatus.PENDING:
                return next_ == AdaptiveDimensionSegmentStatus.ACTIVE or next_ == AdaptiveDimensionSegmentStatus.CLOSED
            case AdaptiveDimensionSegmentStatus.ACTIVE:
                match next_:
                    case AdaptiveDimensionSegmentStatus.SUSPENDED | AdaptiveDimensionSegmentStatus.CLOSED:
                        return True
                return False
            case AdaptiveDimensionSegmentStatus.SUSPENDED:
                return next_ == AdaptiveDimensionSegmentStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveDimensionSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dimension segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.cost - float(self.ends_at), 2)

    def copy(self) -> AdaptiveDimensionSegment:
        return AdaptiveDimensionSegment(
            code=self.code,
            name=self.name,
            limit=self.limit,
            ends_at=self.ends_at,
            cost=self.cost,
            attributes=self.attributes,
            column=self.column,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_dimension_segment(code: str, name: str) -> AdaptiveDimensionSegment:
    """Starts a adaptive dimension segment in status draft."""
    return AdaptiveDimensionSegment(
        code=code,
        name=name,
        limit=0,
        ends_at=0,
        cost=0.0,
        attributes={},
        column="",
        score=0.0,
        status=AdaptiveDimensionSegmentStatus.DRAFT,
    )


class AdaptiveDimensionSegmentRule(Protocol):
    """A rule a adaptive dimension segment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDimensionSegment) -> list[str]: ...


@dataclass
class AdaptiveDimensionSegmentAllowedColumnRule:
    allowed: list[str]

    def check(self, item: AdaptiveDimensionSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is expired"]
        return []


@dataclass
class AdaptiveDimensionSegmentNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveDimensionSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDimensionSegmentColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveDimensionSegment) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDimensionSegmentCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveDimensionSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveDimensionSegmentValidator:
    """Runs every rule of a adaptive dimension segment."""

    rules: list[AdaptiveDimensionSegmentRule]

    def validate(self, item: AdaptiveDimensionSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDimensionSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDimensionSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_dimension_segment_validator() -> AdaptiveDimensionSegmentValidator:
    return AdaptiveDimensionSegmentValidator(
        rules=[AdaptiveDimensionSegmentAllowedColumnRule(allowed=["seasonal", "lenient"]), AdaptiveDimensionSegmentNameLengthRule(max_length=120), AdaptiveDimensionSegmentColumnLengthRule(max_length=120), AdaptiveDimensionSegmentCodePrefixRule(prefix="Q")],
    )


@dataclass
class AdaptiveDimensionSegmentView:
    """How screens and exports show a adaptive dimension segment."""

    code_text: str
    name: str
    limit: str
    ends_at_text: str
    cost: str
    column: str
    score: str
    status_label: str


def to_adaptive_dimension_segment_view(item: AdaptiveDimensionSegment) -> AdaptiveDimensionSegmentView:
    return AdaptiveDimensionSegmentView(
        code_text=truncate(item.code, 64),
        name=item.name,
        limit=str(item.limit),
        ends_at_text=str(item.ends_at),
        cost=format(item.cost, ".2f"),
        column=truncate(item.column, 64),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_dimension_segment_views(
    items: list[AdaptiveDimensionSegment],
) -> list[AdaptiveDimensionSegmentView]:
    views: list[AdaptiveDimensionSegmentView] = []
    for item in items:
        views.append(to_adaptive_dimension_segment_view(item))
    return views


def sum_adaptive_dimension_segment_view(view: AdaptiveDimensionSegmentView) -> float:
    parsed_limit = int(view.limit)
    parsed_ends_at = int(view.ends_at_text)
    parsed_cost = float(view.cost)
    return float(parsed_limit) + float(parsed_ends_at) + parsed_cost


@dataclass
class AdaptiveDimensionSegmentReport:
    """Totals of adaptive dimension segments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_dimension_segment_report(
    title: str,
    items: list[AdaptiveDimensionSegment],
    clock: Clock,
) -> AdaptiveDimensionSegmentReport:
    groups: dict[str, list[AdaptiveDimensionSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveDimensionSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return AdaptiveDimensionSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_dimension_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_dimension_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-dimension-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_query_plan_policies_for_segment(items: list[AdaptiveQueryPlanPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_adaptive_dimension_segments_from_policy(
    items: list[AdaptiveQueryPlanPolicy],
) -> list[AdaptiveDimensionSegment]:
    out: list[AdaptiveDimensionSegment] = []
    for item in items:
        derived = new_adaptive_dimension_segment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_adaptive_dimension_segment(item: AdaptiveDimensionSegment) -> str:
    return classify_adaptive_query_plan_policy(item.projected_volume())
