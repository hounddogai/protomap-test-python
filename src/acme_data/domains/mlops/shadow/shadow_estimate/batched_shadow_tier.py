"""Batched shadow tiers: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedShadowTierStatus(StrEnum):
    """Where a batched shadow tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedShadowTier:
    """A batched shadow tier as the shadow team keeps it."""

    code: str
    title: str
    feature_name: str
    capacity: int
    batch_size: int
    status: BatchedShadowTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedShadowTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedShadowTierStatus) -> bool:
        match self.status:
            case BatchedShadowTierStatus.CREATED:
                return next_ == BatchedShadowTierStatus.PUBLISHED or next_ == BatchedShadowTierStatus.RETIRED
            case BatchedShadowTierStatus.VALIDATED:
                return next_ == BatchedShadowTierStatus.PUBLISHED or next_ == BatchedShadowTierStatus.RETIRED
            case BatchedShadowTierStatus.PUBLISHED:
                return next_ == BatchedShadowTierStatus.RETIRED
        return False

    def move_to(self, next_: BatchedShadowTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched shadow tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(float(self.capacity) + float(self.batch_size), 2)

    def copy(self) -> BatchedShadowTier:
        return BatchedShadowTier(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            capacity=self.capacity,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_shadow_tier(code: str, title: str) -> BatchedShadowTier:
    """Starts a batched shadow tier in status created."""
    return BatchedShadowTier(
        code=code,
        title=title,
        feature_name="",
        capacity=0,
        batch_size=0,
        status=BatchedShadowTierStatus.CREATED,
    )


class BatchedShadowTierRule(Protocol):
    """A rule a batched shadow tier must pass. Check returns its problems, or none."""

    def check(self, item: BatchedShadowTier) -> list[str]: ...


@dataclass
class BatchedShadowTierAllowedTitleRule:
    allowed: list[str]

    def check(self, item: BatchedShadowTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class BatchedShadowTierBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BatchedShadowTier) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BatchedShadowTierTitleLengthRule:
    max_length: int

    def check(self, item: BatchedShadowTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedShadowTierRequiredFeatureNameRule:
    message: str

    def check(self, item: BatchedShadowTier) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedShadowTierValidator:
    """Runs every rule of a batched shadow tier."""

    rules: list[BatchedShadowTierRule]

    def validate(self, item: BatchedShadowTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedShadowTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedShadowTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_shadow_tier_validator() -> BatchedShadowTierValidator:
    return BatchedShadowTierValidator(
        rules=[BatchedShadowTierAllowedTitleRule(allowed=[]), BatchedShadowTierBatchSizeRangeRule(min=32, max=3600), BatchedShadowTierTitleLengthRule(max_length=32), BatchedShadowTierRequiredFeatureNameRule(message="batched shadow tier needs this field")],
    )


@dataclass
class BatchedShadowTierView:
    """How screens and exports show a batched shadow tier."""

    code: str
    title: str
    feature_name_text: str
    capacity: str
    batch_size: str
    status_label: str


def to_batched_shadow_tier_view(item: BatchedShadowTier) -> BatchedShadowTierView:
    return BatchedShadowTierView(
        code=item.code,
        title=truncate(item.title, 80),
        feature_name_text=item.feature_name,
        capacity=str(item.capacity),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_batched_shadow_tier_views(items: list[BatchedShadowTier]) -> list[BatchedShadowTierView]:
    views: list[BatchedShadowTierView] = []
    for item in items:
        views.append(to_batched_shadow_tier_view(item))
    return views


def sum_batched_shadow_tier_view(view: BatchedShadowTierView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_capacity) + float(parsed_batch_size)


@dataclass
class BatchedShadowTierReport:
    """Totals of batched shadow tiers by title."""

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


def build_batched_shadow_tier_report(
    title: str,
    items: list[BatchedShadowTier],
    clock: Clock,
) -> BatchedShadowTierReport:
    groups: dict[str, list[BatchedShadowTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedShadowTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return BatchedShadowTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_shadow_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81795.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81795.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_shadow_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_shadow_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
