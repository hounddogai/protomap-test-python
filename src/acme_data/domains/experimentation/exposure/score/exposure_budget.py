"""Exposure budgets: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureBudgetStatus(StrEnum):
    """Where a exposure budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureBudget:
    """The record of a exposure budget and its current status."""

    code: str
    label: str
    summary: str
    duration_minutes: int
    feature_name: str
    attempts: int
    watermark: int
    status: ExposureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureBudgetStatus) -> bool:
        match self.status:
            case ExposureBudgetStatus.NEW:
                match next_:
                    case ExposureBudgetStatus.DONE:
                        return True
                return False
            case ExposureBudgetStatus.QUEUED:
                return next_ == ExposureBudgetStatus.DONE
            case ExposureBudgetStatus.RUNNING:
                return next_ == ExposureBudgetStatus.DONE
            case ExposureBudgetStatus.DONE:
                return next_ == ExposureBudgetStatus.FAILED
        return False

    def move_to(self, next_: ExposureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.attempts) - float(self.watermark), 2)

    def copy(self) -> ExposureBudget:
        return ExposureBudget(
            code=self.code,
            label=self.label,
            summary=self.summary,
            duration_minutes=self.duration_minutes,
            feature_name=self.feature_name,
            attempts=self.attempts,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_exposure_budget(code: str, label: str) -> ExposureBudget:
    """Starts a exposure budget in status new."""
    return ExposureBudget(
        code=code,
        label=label,
        summary="",
        duration_minutes=0,
        feature_name="",
        attempts=0,
        watermark=0,
        status=ExposureBudgetStatus.NEW,
    )


class ExposureBudgetRule(Protocol):
    """A rule a exposure budget must pass. Check returns its problems, or none."""

    def check(self, item: ExposureBudget) -> list[str]: ...


@dataclass
class ExposureBudgetRequiredFeatureNameRule:
    message: str

    def check(self, item: ExposureBudget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureBudgetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ExposureBudget) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ExposureBudgetCodeLengthRule:
    max_length: int

    def check(self, item: ExposureBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureBudgetLabelLengthRule:
    max_length: int

    def check(self, item: ExposureBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureBudgetFeatureNameLengthRule:
    max_length: int

    def check(self, item: ExposureBudget) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureBudgetValidator:
    """Runs every rule of a exposure budget."""

    rules: list[ExposureBudgetRule]

    def validate(self, item: ExposureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_budget_validator() -> ExposureBudgetValidator:
    return ExposureBudgetValidator(
        rules=[ExposureBudgetRequiredFeatureNameRule(message="exposure budget needs a value"), ExposureBudgetAttemptsRangeRule(min=32, max=120), ExposureBudgetCodeLengthRule(max_length=1000), ExposureBudgetLabelLengthRule(max_length=16), ExposureBudgetFeatureNameLengthRule(max_length=255)],
    )


class ExposureBudgetAdjuster(Protocol):
    """One step of the exposure budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureBudget, value: float) -> float: ...


@dataclass
class LabelExposureBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExposureBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapExposureBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingExposureBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExposureBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExposureBudgetWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ExposureBudget, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentExposureBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExposureBudgetEngine:
    """Runs the exposure budget steps in order and keeps a trace of each."""

    steps: list[ExposureBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposureBudget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_budget_engine() -> ExposureBudgetEngine:
    return ExposureBudgetEngine(
        steps=[LabelExposureBudgetAdjuster(factors={"retail": 1.2, "online": 1.39, "north": 1.0}), CapExposureBudgetAdjuster(cap=13254.0), RoundingExposureBudgetAdjuster(step=0.5), TieredExposureBudgetAdjuster(bounds=[2215.0, 4320.0, 5760.0, 9139.0], rates=[1.03, 1.16, 1.08, 0.92]), ExposureBudgetWatermarkOffsetAdjuster(weight=1.45), PercentExposureBudgetAdjuster(percent=19.0)],
        trace=[],
        floor=4.6,
        ceiling=22410.9,
    )


@dataclass
class ExposureBudgetReport:
    """Totals of exposure budgets by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_exposure_budget_report(title: str, items: list[ExposureBudget], clock: Clock) -> ExposureBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ExposureBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_exposure_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def exposure_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
