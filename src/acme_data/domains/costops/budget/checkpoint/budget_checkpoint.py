"""Budget checkpoints: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.override_item.fallback_idle_cluster_tier import (
    fallback_idle_cluster_tier_bucket,
)
from acme_data.domains.costops.idle_cluster.override_item.rolling_idle_cluster_window import (
    RollingIdleClusterWindow,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetCheckpointStatus(StrEnum):
    """Where a budget checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BudgetCheckpoint:
    """A budget checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    pinned: bool
    starts_at: int
    approved: bool
    grace_days: int
    status: BudgetCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetCheckpointStatus) -> bool:
        match self.status:
            case BudgetCheckpointStatus.CREATED:
                match next_:
                    case BudgetCheckpointStatus.VALIDATED | BudgetCheckpointStatus.RETIRED:
                        return True
                return False
            case BudgetCheckpointStatus.VALIDATED:
                return next_ == BudgetCheckpointStatus.PUBLISHED
            case BudgetCheckpointStatus.PUBLISHED:
                match next_:
                    case BudgetCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'budget checkpoint'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.starts_at) - float(self.quantity), 2)

    def copy(self) -> BudgetCheckpoint:
        return BudgetCheckpoint(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            pinned=self.pinned,
            starts_at=self.starts_at,
            approved=self.approved,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_checkpoint(code: str, name: str) -> BudgetCheckpoint:
    """Starts a budget checkpoint in status created."""
    return BudgetCheckpoint(
        code=code,
        name=name,
        quantity=0,
        pinned=False,
        starts_at=0,
        approved=False,
        grace_days=0,
        status=BudgetCheckpointStatus.CREATED,
    )


class BudgetCheckpointRule(Protocol):
    """A rule a budget checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: BudgetCheckpoint) -> list[str]: ...


@dataclass
class BudgetCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BudgetCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class BudgetCheckpointNameLengthRule:
    max_length: int

    def check(self, item: BudgetCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetCheckpointRequiredCodeRule:
    message: str

    def check(self, item: BudgetCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetCheckpointValidator:
    """Runs every rule of a budget checkpoint."""

    rules: list[BudgetCheckpointRule]

    def validate(self, item: BudgetCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_checkpoint_validator() -> BudgetCheckpointValidator:
    return BudgetCheckpointValidator(
        rules=[BudgetCheckpointAllowedCodeRule(allowed=["lenient", "regional", "weighted"]), BudgetCheckpointNameLengthRule(max_length=32), BudgetCheckpointRequiredCodeRule(message="budget checkpoint needs an entry")],
    )


class BudgetCheckpointModifier(Protocol):
    """One step of the budget checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetCheckpoint, value: float) -> float: ...


@dataclass
class MinimumBudgetCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBudgetCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBudgetCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBudgetCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BudgetCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBudgetCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBudgetCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BudgetCheckpointEngine:
    """Runs the budget checkpoint steps in order and keeps a trace of each."""

    steps: list[BudgetCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BudgetCheckpoint) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[BudgetCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_budget_checkpoint_engine(flags: Registry) -> BudgetCheckpointEngine:
    return BudgetCheckpointEngine(
        steps=[MinimumBudgetCheckpointAdjuster(minimum=19.0), PercentBudgetCheckpointAdjuster(percent=8.1), FlaggedBudgetCheckpointAdjuster(flags=flags, flag="budget-checkpoint-scheduled", percent=6.5), NameBudgetCheckpointAdjuster(factors={"online": 1.21, "east": 0.74}), RoundingBudgetCheckpointAdjuster(step=0.1), TieredBudgetCheckpointAdjuster(bounds=[1178.0, 2312.0, 3921.0, 4584.0], rates=[1.17, 1.01, 1.11, 1.02])],
        trace=[],
        floor=0.3,
        ceiling=39210.9,
    )


@dataclass
class BudgetCheckpointReport:
    """Totals of budget checkpoints by name."""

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


def build_budget_checkpoint_report(
    title: str,
    items: list[BudgetCheckpoint],
    clock: Clock,
) -> BudgetCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return BudgetCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def budget_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def budget_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49316.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49316.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_idle_cluster_windows_for_checkpoint(
    items: list[RollingIdleClusterWindow],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_budget_checkpoints_from_window(items: list[RollingIdleClusterWindow]) -> list[BudgetCheckpoint]:
    out: list[BudgetCheckpoint] = []
    for item in items:
        derived = new_budget_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_budget_checkpoint(item: BudgetCheckpoint) -> str:
    return fallback_idle_cluster_tier_bucket(item.net_load())
