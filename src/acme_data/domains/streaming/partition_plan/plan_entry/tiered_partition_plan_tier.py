"""Tiered partition plan tiers: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredPartitionPlanTierStatus(StrEnum):
    """Where a tiered partition plan tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredPartitionPlanTier:
    """The record of a tiered partition plan tier and its current status."""

    code: str
    label: str
    region: str
    floor_value: float
    threshold: float
    created_at: int
    bytes_scanned: int
    attempts: int
    status: TieredPartitionPlanTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPartitionPlanTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredPartitionPlanTierStatus) -> bool:
        match self.status:
            case TieredPartitionPlanTierStatus.NEW:
                match next_:
                    case TieredPartitionPlanTierStatus.QUEUED:
                        return True
                return False
            case TieredPartitionPlanTierStatus.QUEUED:
                match next_:
                    case TieredPartitionPlanTierStatus.FAILED:
                        return True
                return False
            case TieredPartitionPlanTierStatus.RUNNING:
                return next_ == TieredPartitionPlanTierStatus.DONE or next_ == TieredPartitionPlanTierStatus.FAILED
            case TieredPartitionPlanTierStatus.DONE:
                match next_:
                    case TieredPartitionPlanTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredPartitionPlanTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered partition plan tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered partition plan tier'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.attempts) + self.threshold, 2)

    def copy(self) -> TieredPartitionPlanTier:
        return TieredPartitionPlanTier(
            code=self.code,
            label=self.label,
            region=self.region,
            floor_value=self.floor_value,
            threshold=self.threshold,
            created_at=self.created_at,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_partition_plan_tier(code: str, label: str) -> TieredPartitionPlanTier:
    """Starts a tiered partition plan tier in status new."""
    return TieredPartitionPlanTier(
        code=code,
        label=label,
        region="",
        floor_value=0.0,
        threshold=0.0,
        created_at=0,
        bytes_scanned=0,
        attempts=0,
        status=TieredPartitionPlanTierStatus.NEW,
    )


class TieredPartitionPlanTierRule(Protocol):
    """A rule a tiered partition plan tier must pass. Check returns its problems, or none."""

    def check(self, item: TieredPartitionPlanTier) -> list[str]: ...


@dataclass
class TieredPartitionPlanTierCodePrefixRule:
    prefix: str

    def check(self, item: TieredPartitionPlanTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredPartitionPlanTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredPartitionPlanTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class TieredPartitionPlanTierBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredPartitionPlanTier) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class TieredPartitionPlanTierCodeLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanTierValidator:
    """Runs every rule of a tiered partition plan tier."""

    rules: list[TieredPartitionPlanTierRule]

    def validate(self, item: TieredPartitionPlanTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredPartitionPlanTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPartitionPlanTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_partition_plan_tier_validator() -> TieredPartitionPlanTierValidator:
    return TieredPartitionPlanTierValidator(
        rules=[TieredPartitionPlanTierCodePrefixRule(prefix="X"), TieredPartitionPlanTierAllowedCodeRule(allowed=[]), TieredPartitionPlanTierBytesScannedRangeRule(min=120, max=1000), TieredPartitionPlanTierCodeLengthRule(max_length=255)],
    )


@dataclass
class TieredPartitionPlanTierView:
    """How screens and exports show a tiered partition plan tier."""

    code_text: str
    label: str
    region: str
    floor_value_text: str
    threshold_text: str
    created_at_text: str
    bytes_scanned_text: str
    attempts_text: str
    status_label: str


def to_tiered_partition_plan_tier_view(item: TieredPartitionPlanTier) -> TieredPartitionPlanTierView:
    return TieredPartitionPlanTierView(
        code_text=truncate(item.code, 120),
        label=item.label,
        region=item.region,
        floor_value_text=format(item.floor_value, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        created_at_text=str(item.created_at),
        bytes_scanned_text=str(item.bytes_scanned),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_partition_plan_tier_views(items: list[TieredPartitionPlanTier]) -> list[TieredPartitionPlanTierView]:
    views: list[TieredPartitionPlanTierView] = []
    for item in items:
        views.append(to_tiered_partition_plan_tier_view(item))
    return views


def sum_tiered_partition_plan_tier_view(view: TieredPartitionPlanTierView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_threshold = float(view.threshold_text)
    parsed_created_at = int(view.created_at_text)
    return parsed_floor_value + parsed_threshold + float(parsed_created_at)


def probe_tiered_partition_plan_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-partition-plan-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_partition_plan_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54567.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54567.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_partition_plan_tier(score: float) -> str:
    """Names the band a tiered partition plan tier score falls in."""
    if score < 18.5:
        return "minimal"
    if score < 26.5:
        return "high"
    if score < 60.0:
        return "elevated"
    if score < 86.6:
        return "critical"
    return "ok"
