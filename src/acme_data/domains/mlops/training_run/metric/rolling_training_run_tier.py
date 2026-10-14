"""Rolling training run tiers: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_budget import (
    primary_training_run_budget_weight,
)
from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_manifest import (
    PrimaryTrainingRunManifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingTrainingRunTierStatus(StrEnum):
    """Where a rolling training run tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingTrainingRunTier:
    """A rolling training run tier as the training run team keeps it."""

    code: str
    name: str
    quantity: int
    budget: float
    threshold: float
    retries: int
    partition: str
    status: RollingTrainingRunTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTrainingRunTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingTrainingRunTierStatus) -> bool:
        match self.status:
            case RollingTrainingRunTierStatus.DRAFT:
                match next_:
                    case RollingTrainingRunTierStatus.ACTIVE | RollingTrainingRunTierStatus.CLOSED:
                        return True
                return False
            case RollingTrainingRunTierStatus.PENDING:
                match next_:
                    case RollingTrainingRunTierStatus.SUSPENDED:
                        return True
                return False
            case RollingTrainingRunTierStatus.ACTIVE:
                return next_ == RollingTrainingRunTierStatus.SUSPENDED or next_ == RollingTrainingRunTierStatus.CLOSED
            case RollingTrainingRunTierStatus.SUSPENDED:
                match next_:
                    case RollingTrainingRunTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingTrainingRunTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling training run tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_volume(self) -> float:
        return round(self.threshold * float(self.retries), 2)

    def copy(self) -> RollingTrainingRunTier:
        return RollingTrainingRunTier(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            budget=self.budget,
            threshold=self.threshold,
            retries=self.retries,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_training_run_tier(code: str, name: str) -> RollingTrainingRunTier:
    """Starts a rolling training run tier in status draft."""
    return RollingTrainingRunTier(
        code=code,
        name=name,
        quantity=0,
        budget=0.0,
        threshold=0.0,
        retries=0,
        partition="",
        status=RollingTrainingRunTierStatus.DRAFT,
    )


class RollingTrainingRunTierRule(Protocol):
    """A rule a rolling training run tier must pass. Check returns its problems, or none."""

    def check(self, item: RollingTrainingRunTier) -> list[str]: ...


@dataclass
class RollingTrainingRunTierQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollingTrainingRunTier) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTrainingRunTierCodeLengthRule:
    max_length: int

    def check(self, item: RollingTrainingRunTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTrainingRunTierThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RollingTrainingRunTier) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTrainingRunTierAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: RollingTrainingRunTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is unknown"]
        return []


@dataclass
class RollingTrainingRunTierValidator:
    """Runs every rule of a rolling training run tier."""

    rules: list[RollingTrainingRunTierRule]

    def validate(self, item: RollingTrainingRunTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingTrainingRunTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTrainingRunTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_training_run_tier_validator() -> RollingTrainingRunTierValidator:
    return RollingTrainingRunTierValidator(
        rules=[RollingTrainingRunTierQuantityRangeRule(min=16, max=3600), RollingTrainingRunTierCodeLengthRule(max_length=3600), RollingTrainingRunTierThresholdRangeRule(min=3.9, max=3362.4), RollingTrainingRunTierAllowedPartitionRule(allowed=["default", "scheduled"])],
    )


class RollingTrainingRunTierModifier(Protocol):
    """One step of the rolling training run tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTrainingRunTier, value: float) -> float: ...


@dataclass
class FlaggedRollingTrainingRunTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingTrainingRunTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameRollingTrainingRunTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingTrainingRunTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingTrainingRunTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingTrainingRunTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollingTrainingRunTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingTrainingRunTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingTrainingRunTierEngine:
    """Runs the rolling training run tier steps in order and keeps a trace of each."""

    steps: list[RollingTrainingRunTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingTrainingRunTier) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RollingTrainingRunTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_training_run_tier_engine(flags: Registry) -> RollingTrainingRunTierEngine:
    return RollingTrainingRunTierEngine(
        steps=[FlaggedRollingTrainingRunTierAdjuster(flags=flags, flag="rolling-training-run-tier-global", percent=3.2), NameRollingTrainingRunTierAdjuster(factors={"central": 1.33}), TieredRollingTrainingRunTierAdjuster(bounds=[3016.0, 3480.0, 5253.0, 7817.0], rates=[1.04, 0.99, 0.84, 1.08]), CapRollingTrainingRunTierAdjuster(cap=42576.0)],
        trace=[],
        floor=0.9,
        ceiling=14981.0,
    )


@dataclass
class RollingTrainingRunTierReport:
    """Totals of rolling training run tiers by name."""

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


def build_rolling_training_run_tier_report(
    title: str,
    items: list[RollingTrainingRunTier],
    clock: Clock,
) -> RollingTrainingRunTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingTrainingRunTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_training_run_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_training_run_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16137.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16137.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_training_run_manifests_for_tier(items: list[PrimaryTrainingRunManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_rolling_training_run_tiers_from_manifest(
    items: list[PrimaryTrainingRunManifest],
) -> list[RollingTrainingRunTier]:
    out: list[RollingTrainingRunTier] = []
    for item in items:
        derived = new_rolling_training_run_tier(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_rolling_training_run_tier(item: RollingTrainingRunTier) -> float:
    return primary_training_run_budget_weight(1, True)
