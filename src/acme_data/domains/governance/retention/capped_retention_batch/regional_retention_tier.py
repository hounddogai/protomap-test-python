"""Regional retention tiers: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.assignment.rolling_retention_budget import (
    RollingRetentionBudget,
    rolling_retention_budget_weight,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalRetentionTierStatus(StrEnum):
    """Where a regional retention tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalRetentionTier:
    """One regional retention tier, with what the planners need to act on it."""

    code: str
    title: str
    priority: int
    external_ref: str
    tags: list[str]
    owner_team: str
    row_count: int
    ratio: float
    attempts: int
    status: RegionalRetentionTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRetentionTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalRetentionTierStatus) -> bool:
        match self.status:
            case RegionalRetentionTierStatus.DRAFT:
                return next_ == RegionalRetentionTierStatus.PENDING or next_ == RegionalRetentionTierStatus.ACTIVE
            case RegionalRetentionTierStatus.PENDING:
                return next_ == RegionalRetentionTierStatus.SUSPENDED
            case RegionalRetentionTierStatus.ACTIVE:
                return next_ == RegionalRetentionTierStatus.SUSPENDED
            case RegionalRetentionTierStatus.SUSPENDED:
                match next_:
                    case RegionalRetentionTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRetentionTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional retention tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.priority) - float(self.row_count), 2)

    def copy(self) -> RegionalRetentionTier:
        return RegionalRetentionTier(
            code=self.code,
            title=self.title,
            priority=self.priority,
            external_ref=self.external_ref,
            tags=self.tags,
            owner_team=self.owner_team,
            row_count=self.row_count,
            ratio=self.ratio,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_retention_tier(code: str, title: str) -> RegionalRetentionTier:
    """Starts a regional retention tier in status draft."""
    return RegionalRetentionTier(
        code=code,
        title=title,
        priority=0,
        external_ref="",
        tags=[],
        owner_team="",
        row_count=0,
        ratio=0.0,
        attempts=0,
        status=RegionalRetentionTierStatus.DRAFT,
    )


class RegionalRetentionTierStep(Protocol):
    """One step of the regional retention tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRetentionTier, value: float) -> float: ...


@dataclass
class MinimumRegionalRetentionTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalRetentionTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalRetentionTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalRetentionTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalRetentionTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalRetentionTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalRetentionTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalRetentionTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalRetentionTierEngine:
    """Runs the regional retention tier steps in order and keeps a trace of each."""

    steps: list[RegionalRetentionTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalRetentionTier) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RegionalRetentionTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_retention_tier_engine(flags: Registry) -> RegionalRetentionTierEngine:
    return RegionalRetentionTierEngine(
        steps=[MinimumRegionalRetentionTierAdjuster(minimum=24.8), RoundingRegionalRetentionTierAdjuster(step=1.0), FlaggedRegionalRetentionTierAdjuster(flags=flags, flag="regional-retention-tier-pending", percent=-4.5), CapRegionalRetentionTierAdjuster(cap=9570.0)],
        trace=[],
        floor=4.4,
        ceiling=1838.0,
    )


@dataclass
class RegionalRetentionTierView:
    """How screens and exports show a regional retention tier."""

    code_text: str
    title: str
    priority: str
    external_ref: str
    owner_team: str
    row_count: str
    ratio_text: str
    attempts_text: str
    status_label: str


def to_regional_retention_tier_view(item: RegionalRetentionTier) -> RegionalRetentionTierView:
    return RegionalRetentionTierView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 40),
        priority=str(item.priority),
        external_ref=truncate(item.external_ref, 40),
        owner_team=truncate(item.owner_team, 80),
        row_count=str(item.row_count),
        ratio_text=format(item.ratio, ".2f"),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_regional_retention_tier_views(items: list[RegionalRetentionTier]) -> list[RegionalRetentionTierView]:
    views: list[RegionalRetentionTierView] = []
    for item in items:
        views.append(to_regional_retention_tier_view(item))
    return views


def sum_regional_retention_tier_view(view: RegionalRetentionTierView) -> float:
    parsed_priority = int(view.priority)
    parsed_row_count = int(view.row_count)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_priority) + float(parsed_row_count) + parsed_ratio


def regional_retention_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_retention_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_retention_budgets_for_tier(items: list[RollingRetentionBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_regional_retention_tiers_from_budget(items: list[RollingRetentionBudget]) -> list[RegionalRetentionTier]:
    out: list[RegionalRetentionTier] = []
    for item in items:
        derived = new_regional_retention_tier(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_regional_retention_tier(item: RegionalRetentionTier) -> float:
    return rolling_retention_budget_weight(8, True)
