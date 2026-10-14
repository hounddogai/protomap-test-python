"""Seasonal export budgets: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalExportBudgetStatus(StrEnum):
    """Where a seasonal export budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalExportBudget:
    """A seasonal export budget as the export team keeps it."""

    code: str
    title: str
    row_count: int
    created_at: int
    approved: bool
    archived: bool
    status: SeasonalExportBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExportBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalExportBudgetStatus) -> bool:
        match self.status:
            case SeasonalExportBudgetStatus.PROPOSED:
                match next_:
                    case SeasonalExportBudgetStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalExportBudgetStatus.APPROVED:
                return next_ == SeasonalExportBudgetStatus.WITHDRAWN
            case SeasonalExportBudgetStatus.REJECTED:
                return next_ == SeasonalExportBudgetStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalExportBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal export budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal export budget'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.row_count) + float(self.created_at), 2)

    def copy(self) -> SeasonalExportBudget:
        return SeasonalExportBudget(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            created_at=self.created_at,
            approved=self.approved,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_export_budget(code: str, title: str) -> SeasonalExportBudget:
    """Starts a seasonal export budget in status proposed."""
    return SeasonalExportBudget(
        code=code,
        title=title,
        row_count=0,
        created_at=0,
        approved=False,
        archived=False,
        status=SeasonalExportBudgetStatus.PROPOSED,
    )


class SeasonalExportBudgetRule(Protocol):
    """A rule a seasonal export budget must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExportBudget) -> list[str]: ...


@dataclass
class SeasonalExportBudgetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExportBudget) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExportBudgetCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExportBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportBudgetRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExportBudget) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExportBudgetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SeasonalExportBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class SeasonalExportBudgetValidator:
    """Runs every rule of a seasonal export budget."""

    rules: list[SeasonalExportBudgetRule]

    def validate(self, item: SeasonalExportBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExportBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExportBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_export_budget_validator() -> SeasonalExportBudgetValidator:
    return SeasonalExportBudgetValidator(
        rules=[SeasonalExportBudgetCreatedAtRangeRule(min=16, max=80), SeasonalExportBudgetCodeLengthRule(max_length=64), SeasonalExportBudgetRowCountRangeRule(min=3600, max=86400), SeasonalExportBudgetAllowedTitleRule(allowed=["tiered"])],
    )


class SeasonalExportBudgetStep(Protocol):
    """One step of the seasonal export budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExportBudget, value: float) -> float: ...


@dataclass
class SeasonalExportBudgetRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: SeasonalExportBudget, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TitleSeasonalExportBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalExportBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalExportBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExportBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalExportBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExportBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalExportBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExportBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalExportBudgetEngine:
    """Runs the seasonal export budget steps in order and keeps a trace of each."""

    steps: list[SeasonalExportBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExportBudget) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[SeasonalExportBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_export_budget_engine(flags: Registry) -> SeasonalExportBudgetEngine:
    return SeasonalExportBudgetEngine(
        steps=[SeasonalExportBudgetRowCountOffsetAdjuster(weight=1.64), TitleSeasonalExportBudgetAdjuster(factors={"online": 1.37, "north": 1.27, "south": 1.13}), FlaggedSeasonalExportBudgetAdjuster(flags=flags, flag="seasonal-export-budget-global", percent=-9.1), TieredSeasonalExportBudgetAdjuster(bounds=[1311.0, 3505.0, 4816.0, 8850.0], rates=[0.81, 1.02, 0.85, 1.11]), CapSeasonalExportBudgetAdjuster(cap=4705.0)],
        trace=[],
        floor=4.1,
        ceiling=79798.9,
    )


def seasonal_export_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def seasonal_export_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33169.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33169.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_export_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-export-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
