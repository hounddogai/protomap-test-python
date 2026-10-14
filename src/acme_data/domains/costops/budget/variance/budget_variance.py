"""Budget variances: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BudgetVarianceStatus(StrEnum):
    """Where a budget variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BudgetVariance:
    """One budget variance, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    starts_at: int
    threshold: float
    tags: list[str]
    retries: int
    status: BudgetVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetVarianceStatus) -> bool:
        match self.status:
            case BudgetVarianceStatus.REQUESTED:
                match next_:
                    case BudgetVarianceStatus.REVOKED:
                        return True
                return False
            case BudgetVarianceStatus.GRANTED:
                match next_:
                    case BudgetVarianceStatus.REVOKED | BudgetVarianceStatus.EXPIRED:
                        return True
                return False
            case BudgetVarianceStatus.REVOKED:
                return next_ == BudgetVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: BudgetVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(float(self.retries) + self.threshold, 2)

    def copy(self) -> BudgetVariance:
        return BudgetVariance(
            code=self.code,
            name=self.name,
            locale=self.locale,
            starts_at=self.starts_at,
            threshold=self.threshold,
            tags=self.tags,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_budget_variance(code: str, name: str) -> BudgetVariance:
    """Starts a budget variance in status requested."""
    return BudgetVariance(
        code=code,
        name=name,
        locale="",
        starts_at=0,
        threshold=0.0,
        tags=[],
        retries=0,
        status=BudgetVarianceStatus.REQUESTED,
    )


class BudgetVarianceRule(Protocol):
    """A rule a budget variance must pass. Check returns its problems, or none."""

    def check(self, item: BudgetVariance) -> list[str]: ...


@dataclass
class BudgetVarianceLocaleLengthRule:
    max_length: int

    def check(self, item: BudgetVariance) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetVarianceRequiredNameRule:
    message: str

    def check(self, item: BudgetVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetVarianceNameLengthRule:
    max_length: int

    def check(self, item: BudgetVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetVarianceStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: BudgetVariance) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class BudgetVarianceValidator:
    """Runs every rule of a budget variance."""

    rules: list[BudgetVarianceRule]

    def validate(self, item: BudgetVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_variance_validator() -> BudgetVarianceValidator:
    return BudgetVarianceValidator(
        rules=[BudgetVarianceLocaleLengthRule(max_length=86400), BudgetVarianceRequiredNameRule(message="budget variance needs a value"), BudgetVarianceNameLengthRule(max_length=86400), BudgetVarianceStartsAtRangeRule(min=16, max=120)],
    )


class BudgetVarianceAdjuster(Protocol):
    """One step of the budget variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetVariance, value: float) -> float: ...


@dataclass
class BudgetVarianceRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: BudgetVariance, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumBudgetVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBudgetVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBudgetVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetVarianceEngine:
    """Runs the budget variance steps in order and keeps a trace of each."""

    steps: list[BudgetVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetVariance) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_variance_engine() -> BudgetVarianceEngine:
    return BudgetVarianceEngine(
        steps=[BudgetVarianceRetriesOffsetAdjuster(weight=1.64), MinimumBudgetVarianceAdjuster(minimum=17.3), TieredBudgetVarianceAdjuster(bounds=[6035.0, 6299.0], rates=[0.82, 0.83]), PercentBudgetVarianceAdjuster(percent=-18.0)],
        trace=[],
        floor=4.0,
        ceiling=66906.1,
    )


@dataclass
class BudgetVarianceView:
    """How screens and exports show a budget variance."""

    code_text: str
    name_text: str
    locale: str
    starts_at_text: str
    threshold: str
    retries: str
    status_label: str


def to_budget_variance_view(item: BudgetVariance) -> BudgetVarianceView:
    return BudgetVarianceView(
        code_text=truncate(item.code, 120),
        name_text=item.name,
        locale=item.locale,
        starts_at_text=str(item.starts_at),
        threshold=format(item.threshold, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_budget_variance_views(items: list[BudgetVariance]) -> list[BudgetVarianceView]:
    views: list[BudgetVarianceView] = []
    for item in items:
        views.append(to_budget_variance_view(item))
    return views


def sum_budget_variance_view(view: BudgetVarianceView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_threshold = float(view.threshold)
    parsed_retries = int(view.retries)
    return float(parsed_starts_at) + parsed_threshold + float(parsed_retries)


def probe_budget_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_budget_variance(score: float) -> str:
    """Names the band a budget variance score falls in."""
    if score < 15.8:
        return "elevated"
    if score < 73.7:
        return "medium"
    if score < 85.5:
        return "high"
    if score < 89.4:
        return "minimal"
    return "ok"


def budget_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
