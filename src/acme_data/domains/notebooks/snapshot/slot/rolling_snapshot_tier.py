"""Rolling snapshot tiers: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.schedule_summary.adaptive_schedule_cycle import AdaptiveScheduleCycle
from acme_data.domains.notebooks.schedule.schedule_summary.pending_schedule_reservation import (
    classify_pending_schedule_reservation,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RollingSnapshotTierStatus(StrEnum):
    """Where a rolling snapshot tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingSnapshotTier:
    """A rolling snapshot tier. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    owner_team: str
    revision: int
    status: RollingSnapshotTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSnapshotTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingSnapshotTierStatus) -> bool:
        match self.status:
            case RollingSnapshotTierStatus.DRAFT:
                return next_ == RollingSnapshotTierStatus.PENDING or next_ == RollingSnapshotTierStatus.SUSPENDED
            case RollingSnapshotTierStatus.PENDING:
                match next_:
                    case RollingSnapshotTierStatus.SUSPENDED | RollingSnapshotTierStatus.CLOSED:
                        return True
                return False
            case RollingSnapshotTierStatus.ACTIVE:
                return next_ == RollingSnapshotTierStatus.SUSPENDED or next_ == RollingSnapshotTierStatus.CLOSED
            case RollingSnapshotTierStatus.SUSPENDED:
                match next_:
                    case RollingSnapshotTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingSnapshotTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling snapshot tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.quantity) - float(self.revision), 2)

    def copy(self) -> RollingSnapshotTier:
        return RollingSnapshotTier(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            owner_team=self.owner_team,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_snapshot_tier(code: str, title: str) -> RollingSnapshotTier:
    """Starts a rolling snapshot tier in status draft."""
    return RollingSnapshotTier(
        code=code,
        title=title,
        quantity=0,
        owner_team="",
        revision=0,
        status=RollingSnapshotTierStatus.DRAFT,
    )


class RollingSnapshotTierRule(Protocol):
    """A rule a rolling snapshot tier must pass. Check returns its problems, or none."""

    def check(self, item: RollingSnapshotTier) -> list[str]: ...


@dataclass
class RollingSnapshotTierCodeLengthRule:
    max_length: int

    def check(self, item: RollingSnapshotTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSnapshotTierQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollingSnapshotTier) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSnapshotTierRequiredTitleRule:
    message: str

    def check(self, item: RollingSnapshotTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSnapshotTierRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RollingSnapshotTier) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSnapshotTierValidator:
    """Runs every rule of a rolling snapshot tier."""

    rules: list[RollingSnapshotTierRule]

    def validate(self, item: RollingSnapshotTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSnapshotTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSnapshotTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_snapshot_tier_validator() -> RollingSnapshotTierValidator:
    return RollingSnapshotTierValidator(
        rules=[RollingSnapshotTierCodeLengthRule(max_length=32), RollingSnapshotTierQuantityRangeRule(min=32, max=32), RollingSnapshotTierRequiredTitleRule(message="rolling snapshot tier needs an entry"), RollingSnapshotTierRevisionRangeRule(min=16, max=255)],
    )


@dataclass
class RollingSnapshotTierView:
    """How screens and exports show a rolling snapshot tier."""

    code: str
    title_text: str
    quantity: str
    owner_team: str
    revision: str
    status_label: str


def to_rolling_snapshot_tier_view(item: RollingSnapshotTier) -> RollingSnapshotTierView:
    return RollingSnapshotTierView(
        code=item.code,
        title_text=item.title,
        quantity=str(item.quantity),
        owner_team=item.owner_team,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_snapshot_tier_views(items: list[RollingSnapshotTier]) -> list[RollingSnapshotTierView]:
    views: list[RollingSnapshotTierView] = []
    for item in items:
        views.append(to_rolling_snapshot_tier_view(item))
    return views


def sum_rolling_snapshot_tier_view(view: RollingSnapshotTierView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_revision = int(view.revision)
    return float(parsed_quantity) + float(parsed_revision)


def rolling_snapshot_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18752.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18752.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_snapshot_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_rolling_snapshot_tier(score: float) -> str:
    """Names the band a rolling snapshot tier score falls in."""
    if score < 19.3:
        return "low"
    if score < 63.2:
        return "critical"
    if score < 96.8:
        return "elevated"
    return "high"


def rolling_snapshot_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_schedule_cycles_for_tier(items: list[AdaptiveScheduleCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_rolling_snapshot_tiers_from_cycle(items: list[AdaptiveScheduleCycle]) -> list[RollingSnapshotTier]:
    out: list[RollingSnapshotTier] = []
    for item in items:
        derived = new_rolling_snapshot_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_rolling_snapshot_tier(item: RollingSnapshotTier) -> str:
    return classify_pending_schedule_reservation(item.adjusted_value())
