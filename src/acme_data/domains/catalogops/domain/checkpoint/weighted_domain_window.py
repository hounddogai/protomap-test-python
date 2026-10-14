"""Weighted domain windows: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedDomainWindowStatus(StrEnum):
    """Where a weighted domain window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedDomainWindow:
    """The record of a weighted domain window and its current status."""

    code: str
    name: str
    budget: float
    approved: bool
    expires_at: int
    amount: float
    status: WeightedDomainWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDomainWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedDomainWindowStatus) -> bool:
        match self.status:
            case WeightedDomainWindowStatus.PLANNED:
                return next_ == WeightedDomainWindowStatus.SCHEDULED
            case WeightedDomainWindowStatus.SCHEDULED:
                return next_ == WeightedDomainWindowStatus.COMPLETED
            case WeightedDomainWindowStatus.IN_PROGRESS:
                return next_ == WeightedDomainWindowStatus.COMPLETED or next_ == WeightedDomainWindowStatus.CANCELLED
            case WeightedDomainWindowStatus.COMPLETED:
                match next_:
                    case WeightedDomainWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDomainWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted domain window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted domain window'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.expires_at) - self.budget, 2)

    def copy(self) -> WeightedDomainWindow:
        return WeightedDomainWindow(
            code=self.code,
            name=self.name,
            budget=self.budget,
            approved=self.approved,
            expires_at=self.expires_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_domain_window(code: str, name: str) -> WeightedDomainWindow:
    """Starts a weighted domain window in status planned."""
    return WeightedDomainWindow(
        code=code,
        name=name,
        budget=0.0,
        approved=False,
        expires_at=0,
        amount=0.0,
        status=WeightedDomainWindowStatus.PLANNED,
    )


class WeightedDomainWindowRule(Protocol):
    """A rule a weighted domain window must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDomainWindow) -> list[str]: ...


@dataclass
class WeightedDomainWindowRequiredNameRule:
    message: str

    def check(self, item: WeightedDomainWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDomainWindowNameLengthRule:
    max_length: int

    def check(self, item: WeightedDomainWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDomainWindowRequiredCodeRule:
    message: str

    def check(self, item: WeightedDomainWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDomainWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedDomainWindow) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedDomainWindowValidator:
    """Runs every rule of a weighted domain window."""

    rules: list[WeightedDomainWindowRule]

    def validate(self, item: WeightedDomainWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDomainWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDomainWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_domain_window_validator() -> WeightedDomainWindowValidator:
    return WeightedDomainWindowValidator(
        rules=[WeightedDomainWindowRequiredNameRule(message="weighted domain window needs an entry"), WeightedDomainWindowNameLengthRule(max_length=255), WeightedDomainWindowRequiredCodeRule(message="weighted domain window needs this field"), WeightedDomainWindowAmountRangeRule(min=4.8, max=2921.8)],
    )


class WeightedDomainWindowModifier(Protocol):
    """One step of the weighted domain window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDomainWindow, value: float) -> float: ...


@dataclass
class NameWeightedDomainWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WeightedDomainWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedDomainWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedDomainWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedDomainWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDomainWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDomainWindowEngine:
    """Runs the weighted domain window steps in order and keeps a trace of each."""

    steps: list[WeightedDomainWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedDomainWindow) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDomainWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_domain_window_engine(flags: Registry) -> WeightedDomainWindowEngine:
    return WeightedDomainWindowEngine(
        steps=[NameWeightedDomainWindowAdjuster(factors={"east": 1.16}), TieredWeightedDomainWindowAdjuster(bounds=[4882.0, 5492.0, 6863.0], rates=[1.13, 0.98, 0.89]), FlaggedWeightedDomainWindowAdjuster(flags=flags, flag="weighted-domain-window-adaptive", percent=-2.9)],
        trace=[],
        floor=1.4,
        ceiling=96229.0,
    )


def weighted_domain_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76681.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76681.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_weighted_domain_window_code(code: str) -> str:
    """Puts a weighted domain window code in its canonical WDW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDW-"):
        return clean
    return f"WDW-{clean.replace(' ', '-')}"


def probe_weighted_domain_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-domain-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_domain_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
