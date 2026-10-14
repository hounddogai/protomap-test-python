"""Idle cluster schedules: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_review import (
    classify_warehouse_credit_review,
)
from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_tier import WarehouseCreditTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterScheduleStatus(StrEnum):
    """Where a idle cluster schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IdleClusterSchedule:
    """One idle cluster schedule, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    budget: float
    rate: float
    expires_at: int
    status: IdleClusterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IdleClusterScheduleStatus) -> bool:
        match self.status:
            case IdleClusterScheduleStatus.PROPOSED:
                match next_:
                    case IdleClusterScheduleStatus.APPROVED | IdleClusterScheduleStatus.REJECTED:
                        return True
                return False
            case IdleClusterScheduleStatus.APPROVED:
                return next_ == IdleClusterScheduleStatus.REJECTED
            case IdleClusterScheduleStatus.REJECTED:
                return next_ == IdleClusterScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: IdleClusterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.budget * self.rate, 2)

    def copy(self) -> IdleClusterSchedule:
        return IdleClusterSchedule(
            code=self.code,
            title=self.title,
            amount=self.amount,
            budget=self.budget,
            rate=self.rate,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_schedule(code: str, title: str) -> IdleClusterSchedule:
    """Starts a idle cluster schedule in status proposed."""
    return IdleClusterSchedule(
        code=code,
        title=title,
        amount=0.0,
        budget=0.0,
        rate=0.0,
        expires_at=0,
        status=IdleClusterScheduleStatus.PROPOSED,
    )


class IdleClusterScheduleRule(Protocol):
    """A rule a idle cluster schedule must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterSchedule) -> list[str]: ...


@dataclass
class IdleClusterScheduleRateRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterSchedule) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterScheduleCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterScheduleRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterScheduleRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterScheduleValidator:
    """Runs every rule of a idle cluster schedule."""

    rules: list[IdleClusterScheduleRule]

    def validate(self, item: IdleClusterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_schedule_validator() -> IdleClusterScheduleValidator:
    return IdleClusterScheduleValidator(
        rules=[IdleClusterScheduleRateRangeRule(min=4.2, max=433.5), IdleClusterScheduleCodeLengthRule(max_length=86400), IdleClusterScheduleRequiredCodeRule(message="idle cluster schedule needs an entry"), IdleClusterScheduleRequiredTitleRule(message="idle cluster schedule needs this field")],
    )


class IdleClusterScheduleStep(Protocol):
    """One step of the idle cluster schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterSchedule, value: float) -> float: ...


@dataclass
class CapIdleClusterScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIdleClusterScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingIdleClusterScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedIdleClusterScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIdleClusterScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IdleClusterScheduleExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: IdleClusterSchedule, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class IdleClusterScheduleEngine:
    """Runs the idle cluster schedule steps in order and keeps a trace of each."""

    steps: list[IdleClusterScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterSchedule) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_schedule_engine(flags: Registry) -> IdleClusterScheduleEngine:
    return IdleClusterScheduleEngine(
        steps=[CapIdleClusterScheduleAdjuster(cap=48533.0), TieredIdleClusterScheduleAdjuster(bounds=[2776.0, 8000.0, 8213.0, 9504.0], rates=[1.18, 1.18, 1.19, 1.14]), RoundingIdleClusterScheduleAdjuster(step=0.25), FlaggedIdleClusterScheduleAdjuster(flags=flags, flag="idle-cluster-schedule-lenient", percent=4.7), MinimumIdleClusterScheduleAdjuster(minimum=40.2), IdleClusterScheduleExpiresAtOffsetAdjuster(weight=1.93)],
        trace=[],
        floor=2.6,
        ceiling=39841.6,
    )


@dataclass
class IdleClusterScheduleView:
    """How screens and exports show a idle cluster schedule."""

    code: str
    title: str
    amount: str
    budget: str
    rate: str
    expires_at: str
    status_label: str


def to_idle_cluster_schedule_view(item: IdleClusterSchedule) -> IdleClusterScheduleView:
    return IdleClusterScheduleView(
        code=truncate(item.code, 80),
        title=item.title,
        amount=format(item.amount, ".2f"),
        budget=format(item.budget, ".2f"),
        rate=format(item.rate, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_schedule_views(items: list[IdleClusterSchedule]) -> list[IdleClusterScheduleView]:
    views: list[IdleClusterScheduleView] = []
    for item in items:
        views.append(to_idle_cluster_schedule_view(item))
    return views


def sum_idle_cluster_schedule_view(view: IdleClusterScheduleView) -> float:
    parsed_amount = float(view.amount)
    parsed_budget = float(view.budget)
    parsed_rate = float(view.rate)
    return parsed_amount + parsed_budget + parsed_rate


@dataclass
class IdleClusterScheduleReport:
    """Totals of idle cluster schedules by title."""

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


def build_idle_cluster_schedule_report(
    title: str,
    items: list[IdleClusterSchedule],
    clock: Clock,
) -> IdleClusterScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def idle_cluster_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24983.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24983.0:
            break
        spent += amount
        accepted += 1
    return accepted


def idle_cluster_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_warehouse_credit_tiers_for_schedule(items: list[WarehouseCreditTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_idle_cluster_schedules_from_tier(items: list[WarehouseCreditTier]) -> list[IdleClusterSchedule]:
    out: list[IdleClusterSchedule] = []
    for item in items:
        derived = new_idle_cluster_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_idle_cluster_schedule(item: IdleClusterSchedule) -> str:
    return classify_warehouse_credit_review(item.weighted_exposure())
