"""Fallback domain tiers: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackDomainTierStatus(StrEnum):
    """Where a fallback domain tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackDomainTier:
    """The record of a fallback domain tier and its current status."""

    code: str
    title: str
    batch_size: int
    threshold: float
    active: bool
    schema_version: int
    status: FallbackDomainTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDomainTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackDomainTierStatus) -> bool:
        match self.status:
            case FallbackDomainTierStatus.DRAFT:
                return next_ == FallbackDomainTierStatus.PENDING or next_ == FallbackDomainTierStatus.CLOSED
            case FallbackDomainTierStatus.PENDING:
                return next_ == FallbackDomainTierStatus.SUSPENDED or next_ == FallbackDomainTierStatus.CLOSED
            case FallbackDomainTierStatus.ACTIVE:
                return next_ == FallbackDomainTierStatus.CLOSED
            case FallbackDomainTierStatus.SUSPENDED:
                return next_ == FallbackDomainTierStatus.CLOSED
        return False

    def move_to(self, next_: FallbackDomainTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback domain tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'fallback domain tier'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.batch_size) + float(self.schema_version), 2)

    def copy(self) -> FallbackDomainTier:
        return FallbackDomainTier(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            threshold=self.threshold,
            active=self.active,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_domain_tier(code: str, title: str) -> FallbackDomainTier:
    """Starts a fallback domain tier in status draft."""
    return FallbackDomainTier(
        code=code,
        title=title,
        batch_size=0,
        threshold=0.0,
        active=False,
        schema_version=0,
        status=FallbackDomainTierStatus.DRAFT,
    )


class FallbackDomainTierFactor(Protocol):
    """One step of the fallback domain tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDomainTier, value: float) -> float: ...


@dataclass
class PercentFallbackDomainTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackDomainTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleFallbackDomainTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackDomainTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedFallbackDomainTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDomainTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackDomainTierEngine:
    """Runs the fallback domain tier steps in order and keeps a trace of each."""

    steps: list[FallbackDomainTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackDomainTier) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[FallbackDomainTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_domain_tier_engine(flags: Registry) -> FallbackDomainTierEngine:
    return FallbackDomainTierEngine(
        steps=[PercentFallbackDomainTierAdjuster(percent=24.1), TitleFallbackDomainTierAdjuster(factors={"south": 1.14, "north": 1.35}), FlaggedFallbackDomainTierAdjuster(flags=flags, flag="fallback-domain-tier-batched", percent=0.2)],
        trace=[],
        floor=0.2,
        ceiling=91208.5,
    )


@dataclass
class FallbackDomainTierView:
    """How screens and exports show a fallback domain tier."""

    code_text: str
    title_text: str
    batch_size_text: str
    threshold: str
    active: str
    schema_version: str
    status_label: str


def to_fallback_domain_tier_view(item: FallbackDomainTier) -> FallbackDomainTierView:
    return FallbackDomainTierView(
        code_text=item.code,
        title_text=truncate(item.title, 64),
        batch_size_text=str(item.batch_size),
        threshold=format(item.threshold, ".2f"),
        active=f"{item.active}",
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_domain_tier_views(items: list[FallbackDomainTier]) -> list[FallbackDomainTierView]:
    views: list[FallbackDomainTierView] = []
    for item in items:
        views.append(to_fallback_domain_tier_view(item))
    return views


def sum_fallback_domain_tier_view(view: FallbackDomainTierView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_threshold = float(view.threshold)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_batch_size) + parsed_threshold + float(parsed_schema_version)


def normalize_fallback_domain_tier_code(code: str) -> str:
    """Puts a fallback domain tier code in its canonical FDT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDT-"):
        return clean
    return f"FDT-{clean.replace(' ', '-')}"


def fallback_domain_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def fallback_domain_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73363.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73363.0:
            break
        spent += amount
        accepted += 1
    return accepted
