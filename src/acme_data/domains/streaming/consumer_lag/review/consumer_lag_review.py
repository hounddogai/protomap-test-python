"""Consumer lag reviews: the record, its reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagReviewStatus(StrEnum):
    """Where a consumer lag review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagReview:
    """A consumer lag review as the consumer lag team keeps it."""

    code: str
    name: str
    created_at: int
    active: bool
    starts_at: int
    schema_version: int
    quantity: int
    limit: int
    updated_at: int
    budget: float
    freshness_hours: int
    status: ConsumerLagReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagReviewStatus) -> bool:
        match self.status:
            case ConsumerLagReviewStatus.DRAFT:
                return next_ == ConsumerLagReviewStatus.PENDING
            case ConsumerLagReviewStatus.PENDING:
                match next_:
                    case ConsumerLagReviewStatus.SUSPENDED:
                        return True
                return False
            case ConsumerLagReviewStatus.ACTIVE:
                return next_ == ConsumerLagReviewStatus.SUSPENDED
            case ConsumerLagReviewStatus.SUSPENDED:
                match next_:
                    case ConsumerLagReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.limit) * float(self.quantity), 2)

    def copy(self) -> ConsumerLagReview:
        return ConsumerLagReview(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            active=self.active,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            quantity=self.quantity,
            limit=self.limit,
            updated_at=self.updated_at,
            budget=self.budget,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_review(code: str, name: str) -> ConsumerLagReview:
    """Starts a consumer lag review in status draft."""
    return ConsumerLagReview(
        code=code,
        name=name,
        created_at=0,
        active=False,
        starts_at=0,
        schema_version=0,
        quantity=0,
        limit=0,
        updated_at=0,
        budget=0.0,
        freshness_hours=0,
        status=ConsumerLagReviewStatus.DRAFT,
    )


@dataclass
class ConsumerLagReviewReport:
    """Totals of consumer lag reviews by name."""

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


def build_consumer_lag_review_report(
    title: str,
    items: list[ConsumerLagReview],
    clock: Clock,
) -> ConsumerLagReviewReport:
    groups: dict[str, list[ConsumerLagReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ConsumerLagReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 3.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consumer_lag_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_consumer_lag_review(score: float) -> str:
    """Names the band a consumer lag review score falls in."""
    if score < 2.4:
        return "watch"
    if score < 39.6:
        return "minimal"
    if score < 49.5:
        return "ok"
    if score < 59.6:
        return "low"
    return "elevated"


def merge_consumer_lag_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
