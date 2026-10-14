"""Partition plan tiers: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PartitionPlanTierStatus(StrEnum):
    """Where a partition plan tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PartitionPlanTier:
    """One partition plan tier, with what the planners need to act on it."""

    code: str
    name: str
    expires_at: int
    timezone: str
    amount: float
    limit: int
    feature_name: str
    status: PartitionPlanTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanTierStatus) -> bool:
        match self.status:
            case PartitionPlanTierStatus.DRAFT:
                match next_:
                    case PartitionPlanTierStatus.ACTIVE | PartitionPlanTierStatus.SUSPENDED:
                        return True
                return False
            case PartitionPlanTierStatus.PENDING:
                return next_ == PartitionPlanTierStatus.SUSPENDED
            case PartitionPlanTierStatus.ACTIVE:
                match next_:
                    case PartitionPlanTierStatus.SUSPENDED | PartitionPlanTierStatus.CLOSED:
                        return True
                return False
            case PartitionPlanTierStatus.SUSPENDED:
                match next_:
                    case PartitionPlanTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'partition plan tier'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.expires_at) + self.amount, 2)

    def copy(self) -> PartitionPlanTier:
        return PartitionPlanTier(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            timezone=self.timezone,
            amount=self.amount,
            limit=self.limit,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_partition_plan_tier(code: str, name: str) -> PartitionPlanTier:
    """Starts a partition plan tier in status draft."""
    return PartitionPlanTier(
        code=code,
        name=name,
        expires_at=0,
        timezone="",
        amount=0.0,
        limit=0,
        feature_name="",
        status=PartitionPlanTierStatus.DRAFT,
    )


class PartitionPlanTierRule(Protocol):
    """A rule a partition plan tier must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanTier) -> list[str]: ...


@dataclass
class PartitionPlanTierCodeLengthRule:
    max_length: int

    def check(self, item: PartitionPlanTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanTierRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanTierNameLengthRule:
    max_length: int

    def check(self, item: PartitionPlanTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanTierValidator:
    """Runs every rule of a partition plan tier."""

    rules: list[PartitionPlanTierRule]

    def validate(self, item: PartitionPlanTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_tier_validator() -> PartitionPlanTierValidator:
    return PartitionPlanTierValidator(
        rules=[PartitionPlanTierCodeLengthRule(max_length=64), PartitionPlanTierRequiredCodeRule(message="partition plan tier needs a value"), PartitionPlanTierNameLengthRule(max_length=86400)],
    )


@dataclass
class PartitionPlanTierReport:
    """Totals of partition plan tiers by name."""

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


def build_partition_plan_tier_report(
    title: str,
    items: list[PartitionPlanTier],
    clock: Clock,
) -> PartitionPlanTierReport:
    groups: dict[str, list[PartitionPlanTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PartitionPlanTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_partition_plan_tier_code(code: str) -> str:
    """Puts a partition plan tier code in its canonical PPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPT-"):
        return clean
    return f"PPT-{clean.replace(' ', '-')}"


def probe_partition_plan_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
