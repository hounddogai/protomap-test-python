"""Feature view tiers: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_variance.rollback_proposal import RollbackProposal
from acme_data.domains.mlops.rollback.rollback_variance.rollback_record import rollback_record_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FeatureViewTierStatus(StrEnum):
    """Where a feature view tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FeatureViewTier:
    """One feature view tier, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    partition: str
    priority: int
    bytes_scanned: int
    attempts: int
    retries: int
    grace_days: int
    capacity: int
    expires_at: int
    status: FeatureViewTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewTierStatus) -> bool:
        match self.status:
            case FeatureViewTierStatus.OPEN:
                match next_:
                    case FeatureViewTierStatus.ARCHIVED:
                        return True
                return False
            case FeatureViewTierStatus.IN_REVIEW:
                return next_ == FeatureViewTierStatus.ARCHIVED
            case FeatureViewTierStatus.RESOLVED:
                match next_:
                    case FeatureViewTierStatus.REOPENED:
                        return True
                return False
            case FeatureViewTierStatus.REOPENED:
                return next_ == FeatureViewTierStatus.ARCHIVED
        return False

    def move_to(self, next_: FeatureViewTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'feature view tier'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) + float(self.expires_at), 2)

    def copy(self) -> FeatureViewTier:
        return FeatureViewTier(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            partition=self.partition,
            priority=self.priority,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            retries=self.retries,
            grace_days=self.grace_days,
            capacity=self.capacity,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_tier(code: str, title: str) -> FeatureViewTier:
    """Starts a feature view tier in status open."""
    return FeatureViewTier(
        code=code,
        title=title,
        sample_rate=0.0,
        partition="",
        priority=0,
        bytes_scanned=0,
        attempts=0,
        retries=0,
        grace_days=0,
        capacity=0,
        expires_at=0,
        status=FeatureViewTierStatus.OPEN,
    )


class FeatureViewTierFactor(Protocol):
    """One step of the feature view tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewTier, value: float) -> float: ...


@dataclass
class TieredFeatureViewTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleFeatureViewTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FeatureViewTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFeatureViewTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFeatureViewTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFeatureViewTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewTierEngine:
    """Runs the feature view tier steps in order and keeps a trace of each."""

    steps: list[FeatureViewTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FeatureViewTier) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_feature_view_tier_engine(flags: Registry) -> FeatureViewTierEngine:
    return FeatureViewTierEngine(
        steps=[TieredFeatureViewTierAdjuster(bounds=[1832.0, 2646.0, 4616.0, 6701.0], rates=[0.89, 0.87, 1.02, 0.94]), TitleFeatureViewTierAdjuster(factors={"south": 1.36, "east": 1.07}), MinimumFeatureViewTierAdjuster(minimum=31.1), FlaggedFeatureViewTierAdjuster(flags=flags, flag="feature-view-tier-rolling", percent=4.2), PercentFeatureViewTierAdjuster(percent=12.5)],
        trace=[],
        floor=3.5,
        ceiling=71456.5,
    )


@dataclass
class FeatureViewTierView:
    """How screens and exports show a feature view tier."""

    code: str
    title_text: str
    sample_rate: str
    partition_text: str
    priority_text: str
    bytes_scanned_text: str
    attempts: str
    retries: str
    grace_days_text: str
    capacity_text: str
    expires_at_text: str
    status_label: str


def to_feature_view_tier_view(item: FeatureViewTier) -> FeatureViewTierView:
    return FeatureViewTierView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        partition_text=item.partition,
        priority_text=str(item.priority),
        bytes_scanned_text=str(item.bytes_scanned),
        attempts=str(item.attempts),
        retries=str(item.retries),
        grace_days_text=str(item.grace_days),
        capacity_text=str(item.capacity),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_tier_views(items: list[FeatureViewTier]) -> list[FeatureViewTierView]:
    views: list[FeatureViewTierView] = []
    for item in items:
        views.append(to_feature_view_tier_view(item))
    return views


def sum_feature_view_tier_view(view: FeatureViewTierView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_priority = int(view.priority_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_sample_rate + float(parsed_priority) + float(parsed_bytes_scanned)


def feature_view_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def feature_view_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_feature_view_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_feature_view_tier_code(code: str) -> str:
    """Puts a feature view tier code in its canonical FVT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVT-"):
        return clean
    return f"FVT-{clean.replace(' ', '-')}"


def summarize_rollback_proposals_for_tier(items: list[RollbackProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_feature_view_tiers_from_proposal(items: list[RollbackProposal]) -> list[FeatureViewTier]:
    out: list[FeatureViewTier] = []
    for item in items:
        derived = new_feature_view_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_feature_view_tier(item: FeatureViewTier) -> float:
    return rollback_record_weight(5, True)
