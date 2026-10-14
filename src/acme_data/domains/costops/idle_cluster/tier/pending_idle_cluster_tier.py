"""Pending idle cluster tiers: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingIdleClusterTierStatus(StrEnum):
    """Where a pending idle cluster tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingIdleClusterTier:
    """A pending idle cluster tier. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    country: str
    timezone: str
    status: PendingIdleClusterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIdleClusterTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingIdleClusterTierStatus) -> bool:
        match self.status:
            case PendingIdleClusterTierStatus.DRAFT:
                return next_ == PendingIdleClusterTierStatus.PENDING or next_ == PendingIdleClusterTierStatus.CLOSED
            case PendingIdleClusterTierStatus.PENDING:
                match next_:
                    case PendingIdleClusterTierStatus.SUSPENDED | PendingIdleClusterTierStatus.CLOSED:
                        return True
                return False
            case PendingIdleClusterTierStatus.ACTIVE:
                match next_:
                    case PendingIdleClusterTierStatus.SUSPENDED | PendingIdleClusterTierStatus.CLOSED:
                        return True
                return False
            case PendingIdleClusterTierStatus.SUSPENDED:
                match next_:
                    case PendingIdleClusterTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingIdleClusterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending idle cluster tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> PendingIdleClusterTier:
        return PendingIdleClusterTier(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            country=self.country,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_idle_cluster_tier(code: str, title: str) -> PendingIdleClusterTier:
    """Starts a pending idle cluster tier in status draft."""
    return PendingIdleClusterTier(
        code=code,
        title=title,
        watermark=0,
        country="",
        timezone="",
        status=PendingIdleClusterTierStatus.DRAFT,
    )


class PendingIdleClusterTierRule(Protocol):
    """A rule a pending idle cluster tier must pass. Check returns its problems, or none."""

    def check(self, item: PendingIdleClusterTier) -> list[str]: ...


@dataclass
class PendingIdleClusterTierRequiredCountryRule:
    message: str

    def check(self, item: PendingIdleClusterTier) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIdleClusterTierTimezoneLengthRule:
    max_length: int

    def check(self, item: PendingIdleClusterTier) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIdleClusterTierRequiredTitleRule:
    message: str

    def check(self, item: PendingIdleClusterTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIdleClusterTierValidator:
    """Runs every rule of a pending idle cluster tier."""

    rules: list[PendingIdleClusterTierRule]

    def validate(self, item: PendingIdleClusterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingIdleClusterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIdleClusterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_idle_cluster_tier_validator() -> PendingIdleClusterTierValidator:
    return PendingIdleClusterTierValidator(
        rules=[PendingIdleClusterTierRequiredCountryRule(message="pending idle cluster tier needs a value"), PendingIdleClusterTierTimezoneLengthRule(max_length=80), PendingIdleClusterTierRequiredTitleRule(message="pending idle cluster tier needs an entry")],
    )


@dataclass
class PendingIdleClusterTierView:
    """How screens and exports show a pending idle cluster tier."""

    code: str
    title: str
    watermark: str
    country: str
    timezone: str
    status_label: str


def to_pending_idle_cluster_tier_view(item: PendingIdleClusterTier) -> PendingIdleClusterTierView:
    return PendingIdleClusterTierView(
        code=item.code,
        title=item.title,
        watermark=str(item.watermark),
        country=item.country,
        timezone=truncate(item.timezone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_idle_cluster_tier_views(items: list[PendingIdleClusterTier]) -> list[PendingIdleClusterTierView]:
    views: list[PendingIdleClusterTierView] = []
    for item in items:
        views.append(to_pending_idle_cluster_tier_view(item))
    return views


def sum_pending_idle_cluster_tier_view(view: PendingIdleClusterTierView) -> float:
    parsed_watermark = int(view.watermark)
    return float(parsed_watermark)


@dataclass
class PendingIdleClusterTierReport:
    """Totals of pending idle cluster tiers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_pending_idle_cluster_tier_report(
    title: str,
    items: list[PendingIdleClusterTier],
    clock: Clock,
) -> PendingIdleClusterTierReport:
    groups: dict[str, list[PendingIdleClusterTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingIdleClusterTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingIdleClusterTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_idle_cluster_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def pending_idle_cluster_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99530.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99530.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_idle_cluster_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_pending_idle_cluster_tier(score: float) -> str:
    """Names the band a pending idle cluster tier score falls in."""
    if score < 13.6:
        return "critical"
    if score < 15.0:
        return "watch"
    if score < 21.0:
        return "minimal"
    if score < 98.3:
        return "ok"
    return "medium"
