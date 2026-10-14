"""Seasonal mapping budgets: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalMappingBudgetStatus(StrEnum):
    """Where a seasonal mapping budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalMappingBudget:
    """The record of a seasonal mapping budget and its current status."""

    code: str
    label: str
    currency: str
    partition: str
    score: float
    starts_at: int
    pinned: bool
    channel: str
    expires_at: int
    status: SeasonalMappingBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMappingBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMappingBudgetStatus) -> bool:
        match self.status:
            case SeasonalMappingBudgetStatus.DRAFT:
                match next_:
                    case SeasonalMappingBudgetStatus.PENDING:
                        return True
                return False
            case SeasonalMappingBudgetStatus.PENDING:
                match next_:
                    case SeasonalMappingBudgetStatus.ACTIVE:
                        return True
                return False
            case SeasonalMappingBudgetStatus.ACTIVE:
                return next_ == SeasonalMappingBudgetStatus.SUSPENDED or next_ == SeasonalMappingBudgetStatus.CLOSED
            case SeasonalMappingBudgetStatus.SUSPENDED:
                match next_:
                    case SeasonalMappingBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMappingBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal mapping budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal mapping budget'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.expires_at) - self.score, 2)

    def copy(self) -> SeasonalMappingBudget:
        return SeasonalMappingBudget(
            code=self.code,
            label=self.label,
            currency=self.currency,
            partition=self.partition,
            score=self.score,
            starts_at=self.starts_at,
            pinned=self.pinned,
            channel=self.channel,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_mapping_budget(code: str, label: str) -> SeasonalMappingBudget:
    """Starts a seasonal mapping budget in status draft."""
    return SeasonalMappingBudget(
        code=code,
        label=label,
        currency="",
        partition="",
        score=0.0,
        starts_at=0,
        pinned=False,
        channel="",
        expires_at=0,
        status=SeasonalMappingBudgetStatus.DRAFT,
    )


class SeasonalMappingBudgetRule(Protocol):
    """A rule a seasonal mapping budget must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMappingBudget) -> list[str]: ...


@dataclass
class SeasonalMappingBudgetRequiredPartitionRule:
    message: str

    def check(self, item: SeasonalMappingBudget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMappingBudgetRequiredLabelRule:
    message: str

    def check(self, item: SeasonalMappingBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMappingBudgetRequiredCurrencyRule:
    message: str

    def check(self, item: SeasonalMappingBudget) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMappingBudgetValidator:
    """Runs every rule of a seasonal mapping budget."""

    rules: list[SeasonalMappingBudgetRule]

    def validate(self, item: SeasonalMappingBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMappingBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMappingBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_mapping_budget_validator() -> SeasonalMappingBudgetValidator:
    return SeasonalMappingBudgetValidator(
        rules=[SeasonalMappingBudgetRequiredPartitionRule(message="seasonal mapping budget needs a value"), SeasonalMappingBudgetRequiredLabelRule(message="seasonal mapping budget needs an entry"), SeasonalMappingBudgetRequiredCurrencyRule(message="seasonal mapping budget needs a value")],
    )


class SeasonalMappingBudgetAdjuster(Protocol):
    """One step of the seasonal mapping budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMappingBudget, value: float) -> float: ...


@dataclass
class MinimumSeasonalMappingBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMappingBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalMappingBudgetScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SeasonalMappingBudget, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedSeasonalMappingBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalMappingBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalMappingBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMappingBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalMappingBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalMappingBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelSeasonalMappingBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalMappingBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalMappingBudgetEngine:
    """Runs the seasonal mapping budget steps in order and keeps a trace of each."""

    steps: list[SeasonalMappingBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalMappingBudget) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalMappingBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_mapping_budget_engine(flags: Registry) -> SeasonalMappingBudgetEngine:
    return SeasonalMappingBudgetEngine(
        steps=[MinimumSeasonalMappingBudgetAdjuster(minimum=16.0), SeasonalMappingBudgetScoreOffsetAdjuster(weight=0.06), FlaggedSeasonalMappingBudgetAdjuster(flags=flags, flag="seasonal-mapping-budget-legacy", percent=8.9), PercentSeasonalMappingBudgetAdjuster(percent=-15.6), RoundingSeasonalMappingBudgetAdjuster(step=0.05), ChannelSeasonalMappingBudgetAdjuster(factors={"retail": 0.97, "east": 1.19})],
        trace=[],
        floor=2.2,
        ceiling=99178.7,
    )


def normalize_seasonal_mapping_budget_code(code: str) -> str:
    """Puts a seasonal mapping budget code in its canonical SMB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMB-"):
        return clean
    return f"SMB-{clean.replace(' ', '-')}"


def seasonal_mapping_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_mapping_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_seasonal_mapping_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
