"""Warehouse credit estimates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditEstimateStatus(StrEnum):
    """Where a warehouse credit estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WarehouseCreditEstimate:
    """One warehouse credit estimate, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    accuracy: float
    quantity: int
    description: str
    discount: float
    expires_at: int
    ceiling: float
    status: WarehouseCreditEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditEstimateStatus) -> bool:
        match self.status:
            case WarehouseCreditEstimateStatus.CREATED:
                return next_ == WarehouseCreditEstimateStatus.VALIDATED or next_ == WarehouseCreditEstimateStatus.RETIRED
            case WarehouseCreditEstimateStatus.VALIDATED:
                match next_:
                    case WarehouseCreditEstimateStatus.RETIRED:
                        return True
                return False
            case WarehouseCreditEstimateStatus.PUBLISHED:
                return next_ == WarehouseCreditEstimateStatus.RETIRED
        return False

    def move_to(self, next_: WarehouseCreditEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'warehouse credit estimate'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.quantity) + self.discount, 2)

    def copy(self) -> WarehouseCreditEstimate:
        return WarehouseCreditEstimate(
            code=self.code,
            title=self.title,
            drift=self.drift,
            accuracy=self.accuracy,
            quantity=self.quantity,
            description=self.description,
            discount=self.discount,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_warehouse_credit_estimate(code: str, title: str) -> WarehouseCreditEstimate:
    """Starts a warehouse credit estimate in status created."""
    return WarehouseCreditEstimate(
        code=code,
        title=title,
        drift=0.0,
        accuracy=0.0,
        quantity=0,
        description="",
        discount=0.0,
        expires_at=0,
        ceiling=0.0,
        status=WarehouseCreditEstimateStatus.CREATED,
    )


class WarehouseCreditEstimateRule(Protocol):
    """A rule a warehouse credit estimate must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditEstimate) -> list[str]: ...


@dataclass
class WarehouseCreditEstimateDescriptionLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditEstimate) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditEstimate) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditEstimateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditEstimate) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditEstimateValidator:
    """Runs every rule of a warehouse credit estimate."""

    rules: list[WarehouseCreditEstimateRule]

    def validate(self, item: WarehouseCreditEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_estimate_validator() -> WarehouseCreditEstimateValidator:
    return WarehouseCreditEstimateValidator(
        rules=[WarehouseCreditEstimateDescriptionLengthRule(max_length=120), WarehouseCreditEstimateDriftRangeRule(min=7.6, max=1739.4), WarehouseCreditEstimateAccuracyRangeRule(min=8.4, max=727.4)],
    )


class WarehouseCreditEstimateStep(Protocol):
    """One step of the warehouse credit estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditEstimate, value: float) -> float: ...


@dataclass
class TitleWarehouseCreditEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WarehouseCreditEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWarehouseCreditEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWarehouseCreditEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WarehouseCreditEstimateDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: WarehouseCreditEstimate, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedWarehouseCreditEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditEstimateEngine:
    """Runs the warehouse credit estimate steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditEstimate) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_estimate_engine(flags: Registry) -> WarehouseCreditEstimateEngine:
    return WarehouseCreditEstimateEngine(
        steps=[TitleWarehouseCreditEstimateAdjuster(factors={"retail": 0.77}), TieredWarehouseCreditEstimateAdjuster(bounds=[462.0, 1792.0, 8860.0, 9714.0], rates=[0.83, 0.88, 1.06, 1.15]), RoundingWarehouseCreditEstimateAdjuster(step=0.25), WarehouseCreditEstimateDriftOffsetAdjuster(weight=1.22), FlaggedWarehouseCreditEstimateAdjuster(flags=flags, flag="warehouse-credit-estimate-rolling", percent=-1.8)],
        trace=[],
        floor=2.4,
        ceiling=1265.3,
    )


@dataclass
class WarehouseCreditEstimateView:
    """How screens and exports show a warehouse credit estimate."""

    code: str
    title: str
    drift_text: str
    accuracy: str
    quantity_text: str
    description: str
    discount_text: str
    expires_at: str
    ceiling_text: str
    status_label: str


def to_warehouse_credit_estimate_view(item: WarehouseCreditEstimate) -> WarehouseCreditEstimateView:
    return WarehouseCreditEstimateView(
        code=truncate(item.code, 80),
        title=item.title,
        drift_text=format(item.drift, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        quantity_text=str(item.quantity),
        description=item.description,
        discount_text=format(item.discount, ".2f"),
        expires_at=str(item.expires_at),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_estimate_views(items: list[WarehouseCreditEstimate]) -> list[WarehouseCreditEstimateView]:
    views: list[WarehouseCreditEstimateView] = []
    for item in items:
        views.append(to_warehouse_credit_estimate_view(item))
    return views


def sum_warehouse_credit_estimate_view(view: WarehouseCreditEstimateView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_accuracy = float(view.accuracy)
    parsed_quantity = int(view.quantity_text)
    return parsed_drift + parsed_accuracy + float(parsed_quantity)


@dataclass
class WarehouseCreditEstimateReport:
    """Totals of warehouse credit estimates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_warehouse_credit_estimate_report(
    title: str,
    items: list[WarehouseCreditEstimate],
    clock: Clock,
) -> WarehouseCreditEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_warehouse_credit_estimate(score: float) -> str:
    """Names the band a warehouse credit estimate score falls in."""
    if score < 14.3:
        return "watch"
    if score < 85.0:
        return "low"
    if score < 91.7:
        return "high"
    return "medium"


def warehouse_credit_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
