"""Default schedule cycles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultScheduleCycleStatus(StrEnum):
    """Where a default schedule cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultScheduleCycle:
    """One default schedule cycle, with what the planners need to act on it."""

    code: str
    label: str
    accuracy: float
    updated_at: int
    ends_at: int
    region: str
    status: DefaultScheduleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultScheduleCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultScheduleCycleStatus) -> bool:
        match self.status:
            case DefaultScheduleCycleStatus.NEW:
                return next_ == DefaultScheduleCycleStatus.RUNNING or next_ == DefaultScheduleCycleStatus.FAILED
            case DefaultScheduleCycleStatus.QUEUED:
                return next_ == DefaultScheduleCycleStatus.DONE or next_ == DefaultScheduleCycleStatus.FAILED
            case DefaultScheduleCycleStatus.RUNNING:
                return next_ == DefaultScheduleCycleStatus.FAILED
            case DefaultScheduleCycleStatus.DONE:
                match next_:
                    case DefaultScheduleCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultScheduleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schedule cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default schedule cycle'} {self.code}"

    def effective_total(self) -> float:
        return round(self.accuracy - float(self.updated_at), 2)

    def copy(self) -> DefaultScheduleCycle:
        return DefaultScheduleCycle(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_schedule_cycle(code: str, label: str) -> DefaultScheduleCycle:
    """Starts a default schedule cycle in status new."""
    return DefaultScheduleCycle(
        code=code,
        label=label,
        accuracy=0.0,
        updated_at=0,
        ends_at=0,
        region="",
        status=DefaultScheduleCycleStatus.NEW,
    )


class DefaultScheduleCycleRule(Protocol):
    """A rule a default schedule cycle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultScheduleCycle) -> list[str]: ...


@dataclass
class DefaultScheduleCycleRequiredRegionRule:
    message: str

    def check(self, item: DefaultScheduleCycle) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultScheduleCycleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: DefaultScheduleCycle) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultScheduleCycleRegionLengthRule:
    max_length: int

    def check(self, item: DefaultScheduleCycle) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultScheduleCycleValidator:
    """Runs every rule of a default schedule cycle."""

    rules: list[DefaultScheduleCycleRule]

    def validate(self, item: DefaultScheduleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultScheduleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultScheduleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schedule_cycle_validator() -> DefaultScheduleCycleValidator:
    return DefaultScheduleCycleValidator(
        rules=[DefaultScheduleCycleRequiredRegionRule(message="default schedule cycle needs an entry"), DefaultScheduleCycleAccuracyRangeRule(min=6.7, max=3772.7), DefaultScheduleCycleRegionLengthRule(max_length=120)],
    )


class DefaultScheduleCycleFactor(Protocol):
    """One step of the default schedule cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultScheduleCycle, value: float) -> float: ...


@dataclass
class RoundingDefaultScheduleCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultScheduleCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultScheduleCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultScheduleCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultScheduleCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultScheduleCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultScheduleCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultScheduleCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultScheduleCycleEngine:
    """Runs the default schedule cycle steps in order and keeps a trace of each."""

    steps: list[DefaultScheduleCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultScheduleCycle) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultScheduleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_schedule_cycle_engine(flags: Registry) -> DefaultScheduleCycleEngine:
    return DefaultScheduleCycleEngine(
        steps=[RoundingDefaultScheduleCycleAdjuster(step=0.05), MinimumDefaultScheduleCycleAdjuster(minimum=31.9), CapDefaultScheduleCycleAdjuster(cap=20354.0), FlaggedDefaultScheduleCycleAdjuster(flags=flags, flag="default-schedule-cycle-strict", percent=-1.9)],
        trace=[],
        floor=2.4,
        ceiling=33856.4,
    )


@dataclass
class DefaultScheduleCycleView:
    """How screens and exports show a default schedule cycle."""

    code_text: str
    label: str
    accuracy: str
    updated_at_text: str
    ends_at_text: str
    region: str
    status_label: str


def to_default_schedule_cycle_view(item: DefaultScheduleCycle) -> DefaultScheduleCycleView:
    return DefaultScheduleCycleView(
        code_text=item.code,
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        updated_at_text=str(item.updated_at),
        ends_at_text=str(item.ends_at),
        region=truncate(item.region, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_schedule_cycle_views(items: list[DefaultScheduleCycle]) -> list[DefaultScheduleCycleView]:
    views: list[DefaultScheduleCycleView] = []
    for item in items:
        views.append(to_default_schedule_cycle_view(item))
    return views


def sum_default_schedule_cycle_view(view: DefaultScheduleCycleView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_updated_at = int(view.updated_at_text)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_accuracy + float(parsed_updated_at) + float(parsed_ends_at)


@dataclass
class DefaultScheduleCycleReport:
    """Totals of default schedule cycles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_schedule_cycle_report(
    title: str,
    items: list[DefaultScheduleCycle],
    clock: Clock,
) -> DefaultScheduleCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultScheduleCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_schedule_cycle_code(code: str) -> str:
    """Puts a default schedule cycle code in its canonical DSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSC-"):
        return clean
    return f"DSC-{clean.replace(' ', '-')}"


def default_schedule_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59563.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59563.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_schedule_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_schedule_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
