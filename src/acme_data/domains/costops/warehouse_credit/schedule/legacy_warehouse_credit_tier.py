"""Legacy warehouse credit tiers: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacyWarehouseCreditTierStatus(StrEnum):
    """Where a legacy warehouse credit tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyWarehouseCreditTier:
    """The record of a legacy warehouse credit tier and its current status."""

    code: str
    title: str
    approved: bool
    name: str
    category: str
    starts_at: int
    visible: bool
    schema_version: int
    active: bool
    ends_at: int
    status: LegacyWarehouseCreditTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditTierStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditTierStatus.DRAFT:
                return next_ == LegacyWarehouseCreditTierStatus.PENDING
            case LegacyWarehouseCreditTierStatus.PENDING:
                return next_ == LegacyWarehouseCreditTierStatus.ACTIVE or next_ == LegacyWarehouseCreditTierStatus.SUSPENDED
            case LegacyWarehouseCreditTierStatus.ACTIVE:
                return next_ == LegacyWarehouseCreditTierStatus.CLOSED
            case LegacyWarehouseCreditTierStatus.SUSPENDED:
                match next_:
                    case LegacyWarehouseCreditTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyWarehouseCreditTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.schema_version) - float(self.ends_at), 2)

    def copy(self) -> LegacyWarehouseCreditTier:
        return LegacyWarehouseCreditTier(
            code=self.code,
            title=self.title,
            approved=self.approved,
            name=self.name,
            category=self.category,
            starts_at=self.starts_at,
            visible=self.visible,
            schema_version=self.schema_version,
            active=self.active,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_warehouse_credit_tier(code: str, title: str) -> LegacyWarehouseCreditTier:
    """Starts a legacy warehouse credit tier in status draft."""
    return LegacyWarehouseCreditTier(
        code=code,
        title=title,
        approved=False,
        name="",
        category="",
        starts_at=0,
        visible=False,
        schema_version=0,
        active=False,
        ends_at=0,
        status=LegacyWarehouseCreditTierStatus.DRAFT,
    )


class LegacyWarehouseCreditTierRule(Protocol):
    """A rule a legacy warehouse credit tier must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditTier) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditTierCodeLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditTierAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyWarehouseCreditTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class LegacyWarehouseCreditTierRequiredCategoryRule:
    message: str

    def check(self, item: LegacyWarehouseCreditTier) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditTierValidator:
    """Runs every rule of a legacy warehouse credit tier."""

    rules: list[LegacyWarehouseCreditTierRule]

    def validate(self, item: LegacyWarehouseCreditTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyWarehouseCreditTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_tier_validator() -> LegacyWarehouseCreditTierValidator:
    return LegacyWarehouseCreditTierValidator(
        rules=[LegacyWarehouseCreditTierCodeLengthRule(max_length=64), LegacyWarehouseCreditTierAllowedTitleRule(allowed=["regional"]), LegacyWarehouseCreditTierRequiredCategoryRule(message="legacy warehouse credit tier needs a value")],
    )


class LegacyWarehouseCreditTierStep(Protocol):
    """One step of the legacy warehouse credit tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyWarehouseCreditTier, value: float) -> float: ...


@dataclass
class MinimumLegacyWarehouseCreditTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyWarehouseCreditTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyWarehouseCreditTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyWarehouseCreditTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryLegacyWarehouseCreditTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyWarehouseCreditTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyWarehouseCreditTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyWarehouseCreditTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyWarehouseCreditTierStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: LegacyWarehouseCreditTier, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredLegacyWarehouseCreditTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyWarehouseCreditTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyWarehouseCreditTierEngine:
    """Runs the legacy warehouse credit tier steps in order and keeps a trace of each."""

    steps: list[LegacyWarehouseCreditTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyWarehouseCreditTier) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LegacyWarehouseCreditTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_warehouse_credit_tier_engine(flags: Registry) -> LegacyWarehouseCreditTierEngine:
    return LegacyWarehouseCreditTierEngine(
        steps=[MinimumLegacyWarehouseCreditTierAdjuster(minimum=8.0), FlaggedLegacyWarehouseCreditTierAdjuster(flags=flags, flag="legacy-warehouse-credit-tier-fallback", percent=-0.4), CategoryLegacyWarehouseCreditTierAdjuster(factors={"online": 0.89}), RoundingLegacyWarehouseCreditTierAdjuster(step=1.0), LegacyWarehouseCreditTierStartsAtOffsetAdjuster(weight=1.81), TieredLegacyWarehouseCreditTierAdjuster(bounds=[2600.0, 4473.0, 7542.0, 9324.0], rates=[1.16, 1.11, 1.14, 0.85])],
        trace=[],
        floor=4.5,
        ceiling=54210.5,
    )


def merge_legacy_warehouse_credit_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_warehouse_credit_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68958.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68958.0:
            break
        spent += amount
        accepted += 1
    return accepted
