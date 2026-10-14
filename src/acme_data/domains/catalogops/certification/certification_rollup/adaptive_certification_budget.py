"""Adaptive certification budgets: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveCertificationBudgetStatus(StrEnum):
    """Where a adaptive certification budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveCertificationBudget:
    """One adaptive certification budget, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    budget: float
    score: float
    notes: str
    status: AdaptiveCertificationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCertificationBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCertificationBudgetStatus) -> bool:
        match self.status:
            case AdaptiveCertificationBudgetStatus.NEW:
                match next_:
                    case AdaptiveCertificationBudgetStatus.QUEUED | AdaptiveCertificationBudgetStatus.FAILED:
                        return True
                return False
            case AdaptiveCertificationBudgetStatus.QUEUED:
                match next_:
                    case AdaptiveCertificationBudgetStatus.RUNNING:
                        return True
                return False
            case AdaptiveCertificationBudgetStatus.RUNNING:
                match next_:
                    case AdaptiveCertificationBudgetStatus.FAILED:
                        return True
                return False
            case AdaptiveCertificationBudgetStatus.DONE:
                return next_ == AdaptiveCertificationBudgetStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveCertificationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive certification budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(self.budget + self.score, 2)

    def copy(self) -> AdaptiveCertificationBudget:
        return AdaptiveCertificationBudget(
            code=self.code,
            title=self.title,
            segment=self.segment,
            budget=self.budget,
            score=self.score,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_certification_budget(code: str, title: str) -> AdaptiveCertificationBudget:
    """Starts a adaptive certification budget in status new."""
    return AdaptiveCertificationBudget(
        code=code,
        title=title,
        segment="",
        budget=0.0,
        score=0.0,
        notes="",
        status=AdaptiveCertificationBudgetStatus.NEW,
    )


class AdaptiveCertificationBudgetRule(Protocol):
    """A rule a adaptive certification budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCertificationBudget) -> list[str]: ...


@dataclass
class AdaptiveCertificationBudgetBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCertificationBudget) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCertificationBudgetCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveCertificationBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCertificationBudgetTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveCertificationBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCertificationBudgetValidator:
    """Runs every rule of a adaptive certification budget."""

    rules: list[AdaptiveCertificationBudgetRule]

    def validate(self, item: AdaptiveCertificationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveCertificationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCertificationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_certification_budget_validator() -> AdaptiveCertificationBudgetValidator:
    return AdaptiveCertificationBudgetValidator(
        rules=[AdaptiveCertificationBudgetBudgetRangeRule(min=1.8, max=241.1), AdaptiveCertificationBudgetCodeLengthRule(max_length=86400), AdaptiveCertificationBudgetTitleLengthRule(max_length=120)],
    )


class AdaptiveCertificationBudgetFactor(Protocol):
    """One step of the adaptive certification budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCertificationBudget, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveCertificationBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveCertificationBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentAdaptiveCertificationBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveCertificationBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveCertificationBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveCertificationBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveCertificationBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveCertificationBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveCertificationBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveCertificationBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveCertificationBudgetBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: AdaptiveCertificationBudget, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class AdaptiveCertificationBudgetEngine:
    """Runs the adaptive certification budget steps in order and keeps a trace of each."""

    steps: list[AdaptiveCertificationBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveCertificationBudget) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCertificationBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_certification_budget_engine(flags: Registry) -> AdaptiveCertificationBudgetEngine:
    return AdaptiveCertificationBudgetEngine(
        steps=[FlaggedAdaptiveCertificationBudgetAdjuster(flags=flags, flag="adaptive-certification-budget-weighted", percent=-1.1), SegmentAdaptiveCertificationBudgetAdjuster(factors={"east": 0.86, "north": 0.77, "central": 0.72}), TieredAdaptiveCertificationBudgetAdjuster(bounds=[2383.0, 2404.0, 3257.0, 5011.0], rates=[0.97, 1.11, 0.91, 1.05]), RoundingAdaptiveCertificationBudgetAdjuster(step=5.0), PercentAdaptiveCertificationBudgetAdjuster(percent=23.9), AdaptiveCertificationBudgetBudgetOffsetAdjuster(weight=1.97)],
        trace=[],
        floor=1.9,
        ceiling=37779.1,
    )


def adaptive_certification_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_adaptive_certification_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-certification-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_certification_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_certification_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85700.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85700.0:
            break
        spent += amount
        accepted += 1
    return accepted
