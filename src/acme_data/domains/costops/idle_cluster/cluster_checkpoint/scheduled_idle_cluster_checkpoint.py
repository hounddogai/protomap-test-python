"""Scheduled idle cluster checkpoints: the record, its validation rules, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.estimate.manual_query_cost_estimate import (
    manual_query_cost_estimate_weight,
)
from acme_data.domains.costops.query_cost.estimate.query_cost_budget import QueryCostBudget
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledIdleClusterCheckpointStatus(StrEnum):
    """Where a scheduled idle cluster checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledIdleClusterCheckpoint:
    """A scheduled idle cluster checkpoint as the idle cluster team keeps it."""

    code: str
    title: str
    tags: list[str]
    pinned: bool
    expires_at: int
    threshold: float
    duration_minutes: int
    maximum: float
    approved: bool
    row_count: int
    status: ScheduledIdleClusterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterCheckpointStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterCheckpointStatus.PLANNED:
                match next_:
                    case ScheduledIdleClusterCheckpointStatus.SCHEDULED | ScheduledIdleClusterCheckpointStatus.CANCELLED:
                        return True
                return False
            case ScheduledIdleClusterCheckpointStatus.SCHEDULED:
                match next_:
                    case ScheduledIdleClusterCheckpointStatus.COMPLETED:
                        return True
                return False
            case ScheduledIdleClusterCheckpointStatus.IN_PROGRESS:
                match next_:
                    case ScheduledIdleClusterCheckpointStatus.COMPLETED | ScheduledIdleClusterCheckpointStatus.CANCELLED:
                        return True
                return False
            case ScheduledIdleClusterCheckpointStatus.COMPLETED:
                match next_:
                    case ScheduledIdleClusterCheckpointStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledIdleClusterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.duration_minutes) * self.threshold, 2)

    def copy(self) -> ScheduledIdleClusterCheckpoint:
        return ScheduledIdleClusterCheckpoint(
            code=self.code,
            title=self.title,
            tags=self.tags,
            pinned=self.pinned,
            expires_at=self.expires_at,
            threshold=self.threshold,
            duration_minutes=self.duration_minutes,
            maximum=self.maximum,
            approved=self.approved,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_idle_cluster_checkpoint(code: str, title: str) -> ScheduledIdleClusterCheckpoint:
    """Starts a scheduled idle cluster checkpoint in status planned."""
    return ScheduledIdleClusterCheckpoint(
        code=code,
        title=title,
        tags=[],
        pinned=False,
        expires_at=0,
        threshold=0.0,
        duration_minutes=0,
        maximum=0.0,
        approved=False,
        row_count=0,
        status=ScheduledIdleClusterCheckpointStatus.PLANNED,
    )


class ScheduledIdleClusterCheckpointRule(Protocol):
    """A rule a scheduled idle cluster checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterCheckpoint) -> list[str]: ...


@dataclass
class ScheduledIdleClusterCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledIdleClusterCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledIdleClusterCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterCheckpointAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledIdleClusterCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class ScheduledIdleClusterCheckpointValidator:
    """Runs every rule of a scheduled idle cluster checkpoint."""

    rules: list[ScheduledIdleClusterCheckpointRule]

    def validate(self, item: ScheduledIdleClusterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIdleClusterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_checkpoint_validator() -> ScheduledIdleClusterCheckpointValidator:
    return ScheduledIdleClusterCheckpointValidator(
        rules=[ScheduledIdleClusterCheckpointCodePrefixRule(prefix="ACM"), ScheduledIdleClusterCheckpointCodeLengthRule(max_length=255), ScheduledIdleClusterCheckpointAllowedTitleRule(allowed=["strict", "default"])],
    )


class ScheduledIdleClusterCheckpointStep(Protocol):
    """One step of the scheduled idle cluster checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIdleClusterCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedScheduledIdleClusterCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledIdleClusterCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledIdleClusterCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledIdleClusterCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledIdleClusterCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledIdleClusterCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledIdleClusterCheckpointEngine:
    """Runs the scheduled idle cluster checkpoint steps in order and keeps a trace of each."""

    steps: list[ScheduledIdleClusterCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledIdleClusterCheckpoint) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledIdleClusterCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_idle_cluster_checkpoint_engine(flags: Registry) -> ScheduledIdleClusterCheckpointEngine:
    return ScheduledIdleClusterCheckpointEngine(
        steps=[FlaggedScheduledIdleClusterCheckpointAdjuster(flags=flags, flag="scheduled-idle-cluster-checkpoint-lenient", percent=-4.2), TieredScheduledIdleClusterCheckpointAdjuster(bounds=[1318.0, 4549.0], rates=[0.85, 0.92]), CapScheduledIdleClusterCheckpointAdjuster(cap=17654.0)],
        trace=[],
        floor=1.7,
        ceiling=95411.1,
    )


def probe_scheduled_idle_cluster_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-idle-cluster-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_idle_cluster_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48617.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48617.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_idle_cluster_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_idle_cluster_checkpoint(score: float) -> str:
    """Names the band a scheduled idle cluster checkpoint score falls in."""
    if score < 35.5:
        return "minimal"
    if score < 55.3:
        return "watch"
    return "ok"


def summarize_query_cost_budgets_for_checkpoint(items: list[QueryCostBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_scheduled_idle_cluster_checkpoints_from_budget(
    items: list[QueryCostBudget],
) -> list[ScheduledIdleClusterCheckpoint]:
    out: list[ScheduledIdleClusterCheckpoint] = []
    for item in items:
        derived = new_scheduled_idle_cluster_checkpoint(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_scheduled_idle_cluster_checkpoint(item: ScheduledIdleClusterCheckpoint) -> float:
    return manual_query_cost_estimate_weight(2, True)
