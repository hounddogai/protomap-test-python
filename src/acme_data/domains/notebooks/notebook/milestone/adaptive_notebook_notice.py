"""Adaptive notebook notices: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.variance.global_schedule_draft import classify_global_schedule_draft
from acme_data.domains.notebooks.schedule.variance.rolling_schedule_variance import RollingScheduleVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveNotebookNoticeStatus(StrEnum):
    """Where a adaptive notebook notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveNotebookNotice:
    """The record of a adaptive notebook notice and its current status."""

    code: str
    name: str
    minimum: float
    description: str
    created_at: int
    capacity: int
    partition: str
    summary: str
    cost: float
    attempts: int
    batch_size: int
    status: AdaptiveNotebookNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveNotebookNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveNotebookNoticeStatus) -> bool:
        match self.status:
            case AdaptiveNotebookNoticeStatus.IDLE:
                return next_ == AdaptiveNotebookNoticeStatus.WARMING or next_ == AdaptiveNotebookNoticeStatus.DRAINING
            case AdaptiveNotebookNoticeStatus.WARMING:
                return next_ == AdaptiveNotebookNoticeStatus.DRAINING or next_ == AdaptiveNotebookNoticeStatus.STOPPED
            case AdaptiveNotebookNoticeStatus.READY:
                return next_ == AdaptiveNotebookNoticeStatus.DRAINING
            case AdaptiveNotebookNoticeStatus.DRAINING:
                match next_:
                    case AdaptiveNotebookNoticeStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveNotebookNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive notebook notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(self.minimum * float(self.capacity), 2)

    def copy(self) -> AdaptiveNotebookNotice:
        return AdaptiveNotebookNotice(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            description=self.description,
            created_at=self.created_at,
            capacity=self.capacity,
            partition=self.partition,
            summary=self.summary,
            cost=self.cost,
            attempts=self.attempts,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_notebook_notice(code: str, name: str) -> AdaptiveNotebookNotice:
    """Starts a adaptive notebook notice in status idle."""
    return AdaptiveNotebookNotice(
        code=code,
        name=name,
        minimum=0.0,
        description="",
        created_at=0,
        capacity=0,
        partition="",
        summary="",
        cost=0.0,
        attempts=0,
        batch_size=0,
        status=AdaptiveNotebookNoticeStatus.IDLE,
    )


class AdaptiveNotebookNoticeRule(Protocol):
    """A rule a adaptive notebook notice must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveNotebookNotice) -> list[str]: ...


@dataclass
class AdaptiveNotebookNoticeCostRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveNotebookNotice) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveNotebookNoticeRequiredPartitionRule:
    message: str

    def check(self, item: AdaptiveNotebookNotice) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveNotebookNoticeCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveNotebookNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveNotebookNoticeValidator:
    """Runs every rule of a adaptive notebook notice."""

    rules: list[AdaptiveNotebookNoticeRule]

    def validate(self, item: AdaptiveNotebookNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveNotebookNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveNotebookNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_notebook_notice_validator() -> AdaptiveNotebookNoticeValidator:
    return AdaptiveNotebookNoticeValidator(
        rules=[AdaptiveNotebookNoticeCostRangeRule(min=1.2, max=1842.2), AdaptiveNotebookNoticeRequiredPartitionRule(message="adaptive notebook notice needs this field"), AdaptiveNotebookNoticeCodeLengthRule(max_length=86400)],
    )


class AdaptiveNotebookNoticeStep(Protocol):
    """One step of the adaptive notebook notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveNotebookNotice, value: float) -> float: ...


@dataclass
class AdaptiveNotebookNoticeCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: AdaptiveNotebookNotice, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class FlaggedAdaptiveNotebookNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveNotebookNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveNotebookNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveNotebookNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveNotebookNoticeEngine:
    """Runs the adaptive notebook notice steps in order and keeps a trace of each."""

    steps: list[AdaptiveNotebookNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveNotebookNotice) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveNotebookNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_notebook_notice_engine(flags: Registry) -> AdaptiveNotebookNoticeEngine:
    return AdaptiveNotebookNoticeEngine(
        steps=[AdaptiveNotebookNoticeCostOffsetAdjuster(weight=0.36), FlaggedAdaptiveNotebookNoticeAdjuster(flags=flags, flag="adaptive-notebook-notice-strict", percent=4.6), PercentAdaptiveNotebookNoticeAdjuster(percent=2.9)],
        trace=[],
        floor=0.8,
        ceiling=88000.5,
    )


@dataclass
class AdaptiveNotebookNoticeView:
    """How screens and exports show a adaptive notebook notice."""

    code: str
    name: str
    minimum_text: str
    description: str
    created_at: str
    capacity: str
    partition_text: str
    summary: str
    cost_text: str
    attempts: str
    batch_size: str
    status_label: str


def to_adaptive_notebook_notice_view(item: AdaptiveNotebookNotice) -> AdaptiveNotebookNoticeView:
    return AdaptiveNotebookNoticeView(
        code=truncate(item.code, 120),
        name=item.name,
        minimum_text=format(item.minimum, ".2f"),
        description=truncate(item.description, 40),
        created_at=str(item.created_at),
        capacity=str(item.capacity),
        partition_text=item.partition,
        summary=item.summary,
        cost_text=format(item.cost, ".2f"),
        attempts=str(item.attempts),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_notebook_notice_views(items: list[AdaptiveNotebookNotice]) -> list[AdaptiveNotebookNoticeView]:
    views: list[AdaptiveNotebookNoticeView] = []
    for item in items:
        views.append(to_adaptive_notebook_notice_view(item))
    return views


def sum_adaptive_notebook_notice_view(view: AdaptiveNotebookNoticeView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_created_at = int(view.created_at)
    parsed_capacity = int(view.capacity)
    return parsed_minimum + float(parsed_created_at) + float(parsed_capacity)


@dataclass
class AdaptiveNotebookNoticeReport:
    """Totals of adaptive notebook notices by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_notebook_notice_report(
    title: str,
    items: list[AdaptiveNotebookNotice],
    clock: Clock,
) -> AdaptiveNotebookNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveNotebookNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_notebook_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12809.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12809.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_notebook_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-notebook-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_notebook_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_notebook_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_rolling_schedule_variances_for_notice(items: list[RollingScheduleVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_adaptive_notebook_notices_from_variance(
    items: list[RollingScheduleVariance],
) -> list[AdaptiveNotebookNotice]:
    out: list[AdaptiveNotebookNotice] = []
    for item in items:
        derived = new_adaptive_notebook_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_adaptive_notebook_notice(item: AdaptiveNotebookNotice) -> str:
    return classify_global_schedule_draft(item.effective_exposure())
