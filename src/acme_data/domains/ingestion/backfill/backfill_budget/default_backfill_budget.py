"""Default backfill budgets: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.budget.backfill_threshold import (
    BackfillThreshold,
    classify_backfill_threshold,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultBackfillBudgetStatus(StrEnum):
    """Where a default backfill budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultBackfillBudget:
    """A default backfill budget. Its code is unique within a tenant."""

    code: str
    label: str
    timezone: str
    margin: float
    version: int
    segment: str
    pinned: bool
    row_count: int
    column: str
    retries: int
    priority: int
    status: DefaultBackfillBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBackfillBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultBackfillBudgetStatus) -> bool:
        match self.status:
            case DefaultBackfillBudgetStatus.REQUESTED:
                match next_:
                    case DefaultBackfillBudgetStatus.REVOKED | DefaultBackfillBudgetStatus.EXPIRED:
                        return True
                return False
            case DefaultBackfillBudgetStatus.GRANTED:
                return next_ == DefaultBackfillBudgetStatus.REVOKED or next_ == DefaultBackfillBudgetStatus.EXPIRED
            case DefaultBackfillBudgetStatus.REVOKED:
                return next_ == DefaultBackfillBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultBackfillBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default backfill budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.row_count) * float(self.version), 2)

    def copy(self) -> DefaultBackfillBudget:
        return DefaultBackfillBudget(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            margin=self.margin,
            version=self.version,
            segment=self.segment,
            pinned=self.pinned,
            row_count=self.row_count,
            column=self.column,
            retries=self.retries,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_backfill_budget(code: str, label: str) -> DefaultBackfillBudget:
    """Starts a default backfill budget in status requested."""
    return DefaultBackfillBudget(
        code=code,
        label=label,
        timezone="",
        margin=0.0,
        version=0,
        segment="",
        pinned=False,
        row_count=0,
        column="",
        retries=0,
        priority=0,
        status=DefaultBackfillBudgetStatus.REQUESTED,
    )


class DefaultBackfillBudgetRule(Protocol):
    """A rule a default backfill budget must pass. Check returns its problems, or none."""

    def check(self, item: DefaultBackfillBudget) -> list[str]: ...


@dataclass
class DefaultBackfillBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultBackfillBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class DefaultBackfillBudgetRequiredSegmentRule:
    message: str

    def check(self, item: DefaultBackfillBudget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBackfillBudgetTimezoneLengthRule:
    max_length: int

    def check(self, item: DefaultBackfillBudget) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBackfillBudgetVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultBackfillBudget) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultBackfillBudgetRequiredCodeRule:
    message: str

    def check(self, item: DefaultBackfillBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBackfillBudgetValidator:
    """Runs every rule of a default backfill budget."""

    rules: list[DefaultBackfillBudgetRule]

    def validate(self, item: DefaultBackfillBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultBackfillBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultBackfillBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_backfill_budget_validator() -> DefaultBackfillBudgetValidator:
    return DefaultBackfillBudgetValidator(
        rules=[DefaultBackfillBudgetAllowedCodeRule(allowed=["adaptive", "rolling", "rolling"]), DefaultBackfillBudgetRequiredSegmentRule(message="default backfill budget needs a value"), DefaultBackfillBudgetTimezoneLengthRule(max_length=120), DefaultBackfillBudgetVersionRangeRule(min=80, max=1000), DefaultBackfillBudgetRequiredCodeRule(message="default backfill budget needs a value")],
    )


class DefaultBackfillBudgetModifier(Protocol):
    """One step of the default backfill budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultBackfillBudget, value: float) -> float: ...


@dataclass
class PercentDefaultBackfillBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultBackfillBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultBackfillBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultBackfillBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultBackfillBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultBackfillBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentDefaultBackfillBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DefaultBackfillBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultBackfillBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultBackfillBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultBackfillBudgetEngine:
    """Runs the default backfill budget steps in order and keeps a trace of each."""

    steps: list[DefaultBackfillBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultBackfillBudget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultBackfillBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_backfill_budget_engine(flags: Registry) -> DefaultBackfillBudgetEngine:
    return DefaultBackfillBudgetEngine(
        steps=[PercentDefaultBackfillBudgetAdjuster(percent=-0.6), RoundingDefaultBackfillBudgetAdjuster(step=1.0), MinimumDefaultBackfillBudgetAdjuster(minimum=27.1), SegmentDefaultBackfillBudgetAdjuster(factors={"retail": 1.04}), FlaggedDefaultBackfillBudgetAdjuster(flags=flags, flag="default-backfill-budget-strict", percent=-3.2)],
        trace=[],
        floor=2.3,
        ceiling=43087.3,
    )


def merge_default_backfill_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_backfill_budget(score: float) -> str:
    """Names the band a default backfill budget score falls in."""
    if score < 19.4:
        return "minimal"
    if score < 50.3:
        return "high"
    if score < 77.9:
        return "low"
    if score < 83.8:
        return "medium"
    return "ok"


def default_backfill_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74756.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74756.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_backfill_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_backfill_thresholds_for_budget(items: list[BackfillThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_default_backfill_budgets_from_threshold(items: list[BackfillThreshold]) -> list[DefaultBackfillBudget]:
    out: list[DefaultBackfillBudget] = []
    for item in items:
        derived = new_default_backfill_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_default_backfill_budget(item: DefaultBackfillBudget) -> str:
    return classify_backfill_threshold(item.net_exposure())
