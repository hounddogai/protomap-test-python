"""Tiered evaluation estimates: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredEvaluationEstimateStatus(StrEnum):
    """Where a tiered evaluation estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredEvaluationEstimate:
    """A tiered evaluation estimate as the evaluation team keeps it."""

    code: str
    name: str
    capacity: int
    source: str
    sample_rate: float
    window_days: int
    created_at: int
    priority: int
    summary: str
    status: TieredEvaluationEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredEvaluationEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredEvaluationEstimateStatus) -> bool:
        match self.status:
            case TieredEvaluationEstimateStatus.IDLE:
                match next_:
                    case TieredEvaluationEstimateStatus.DRAINING:
                        return True
                return False
            case TieredEvaluationEstimateStatus.WARMING:
                match next_:
                    case TieredEvaluationEstimateStatus.READY | TieredEvaluationEstimateStatus.STOPPED:
                        return True
                return False
            case TieredEvaluationEstimateStatus.READY:
                match next_:
                    case TieredEvaluationEstimateStatus.DRAINING | TieredEvaluationEstimateStatus.STOPPED:
                        return True
                return False
            case TieredEvaluationEstimateStatus.DRAINING:
                match next_:
                    case TieredEvaluationEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredEvaluationEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered evaluation estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.priority) - float(self.created_at), 2)

    def copy(self) -> TieredEvaluationEstimate:
        return TieredEvaluationEstimate(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            source=self.source,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            created_at=self.created_at,
            priority=self.priority,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_evaluation_estimate(code: str, name: str) -> TieredEvaluationEstimate:
    """Starts a tiered evaluation estimate in status idle."""
    return TieredEvaluationEstimate(
        code=code,
        name=name,
        capacity=0,
        source="",
        sample_rate=0.0,
        window_days=0,
        created_at=0,
        priority=0,
        summary="",
        status=TieredEvaluationEstimateStatus.IDLE,
    )


class TieredEvaluationEstimateRule(Protocol):
    """A rule a tiered evaluation estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredEvaluationEstimate) -> list[str]: ...


@dataclass
class TieredEvaluationEstimateRequiredCodeRule:
    message: str

    def check(self, item: TieredEvaluationEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredEvaluationEstimateRequiredNameRule:
    message: str

    def check(self, item: TieredEvaluationEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredEvaluationEstimateWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredEvaluationEstimate) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredEvaluationEstimateSourceLengthRule:
    max_length: int

    def check(self, item: TieredEvaluationEstimate) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredEvaluationEstimateCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredEvaluationEstimate) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredEvaluationEstimateValidator:
    """Runs every rule of a tiered evaluation estimate."""

    rules: list[TieredEvaluationEstimateRule]

    def validate(self, item: TieredEvaluationEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredEvaluationEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredEvaluationEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_evaluation_estimate_validator() -> TieredEvaluationEstimateValidator:
    return TieredEvaluationEstimateValidator(
        rules=[TieredEvaluationEstimateRequiredCodeRule(message="tiered evaluation estimate needs this field"), TieredEvaluationEstimateRequiredNameRule(message="tiered evaluation estimate needs this field"), TieredEvaluationEstimateWindowDaysRangeRule(min=1000, max=3600), TieredEvaluationEstimateSourceLengthRule(max_length=16), TieredEvaluationEstimateCapacityRangeRule(min=120, max=86400)],
    )


class TieredEvaluationEstimateFactor(Protocol):
    """One step of the tiered evaluation estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredEvaluationEstimate, value: float) -> float: ...


@dataclass
class TieredTieredEvaluationEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredEvaluationEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredEvaluationEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredEvaluationEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredEvaluationEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredEvaluationEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredEvaluationEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredEvaluationEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredEvaluationEstimateCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: TieredEvaluationEstimate, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedTieredEvaluationEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredEvaluationEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredEvaluationEstimateEngine:
    """Runs the tiered evaluation estimate steps in order and keeps a trace of each."""

    steps: list[TieredEvaluationEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredEvaluationEstimate) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredEvaluationEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_evaluation_estimate_engine(flags: Registry) -> TieredEvaluationEstimateEngine:
    return TieredEvaluationEstimateEngine(
        steps=[TieredTieredEvaluationEstimateAdjuster(bounds=[3254.0, 5470.0, 8642.0, 8708.0], rates=[0.88, 0.82, 1.08, 1.02]), RoundingTieredEvaluationEstimateAdjuster(step=1.0), PercentTieredEvaluationEstimateAdjuster(percent=-18.8), MinimumTieredEvaluationEstimateAdjuster(minimum=3.7), TieredEvaluationEstimateCreatedAtOffsetAdjuster(weight=1.65), FlaggedTieredEvaluationEstimateAdjuster(flags=flags, flag="tiered-evaluation-estimate-lenient", percent=6.3)],
        trace=[],
        floor=2.6,
        ceiling=62279.2,
    )


@dataclass
class TieredEvaluationEstimateReport:
    """Totals of tiered evaluation estimates by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_evaluation_estimate_report(
    title: str,
    items: list[TieredEvaluationEstimate],
    clock: Clock,
) -> TieredEvaluationEstimateReport:
    groups: dict[str, list[TieredEvaluationEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredEvaluationEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return TieredEvaluationEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_evaluation_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33817.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33817.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_evaluation_estimate(score: float) -> str:
    """Names the band a tiered evaluation estimate score falls in."""
    if score < 16.0:
        return "minimal"
    if score < 17.2:
        return "watch"
    if score < 23.1:
        return "elevated"
    if score < 26.0:
        return "low"
    return "medium"
