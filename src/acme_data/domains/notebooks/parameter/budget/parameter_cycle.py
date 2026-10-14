"""Parameter cycles: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterCycleStatus(StrEnum):
    """Where a parameter cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ParameterCycle:
    """One parameter cycle, with what the planners need to act on it."""

    code: str
    name: str
    priority: int
    model_id: str
    threshold: float
    amount: float
    drift: float
    null_ratio: float
    feature_name: str
    attempts: int
    capacity: int
    status: ParameterCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ParameterCycleStatus) -> bool:
        match self.status:
            case ParameterCycleStatus.PROPOSED:
                return next_ == ParameterCycleStatus.APPROVED or next_ == ParameterCycleStatus.REJECTED
            case ParameterCycleStatus.APPROVED:
                return next_ == ParameterCycleStatus.REJECTED or next_ == ParameterCycleStatus.WITHDRAWN
            case ParameterCycleStatus.REJECTED:
                return next_ == ParameterCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ParameterCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) + float(self.priority), 2)

    def copy(self) -> ParameterCycle:
        return ParameterCycle(
            code=self.code,
            name=self.name,
            priority=self.priority,
            model_id=self.model_id,
            threshold=self.threshold,
            amount=self.amount,
            drift=self.drift,
            null_ratio=self.null_ratio,
            feature_name=self.feature_name,
            attempts=self.attempts,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_cycle(code: str, name: str) -> ParameterCycle:
    """Starts a parameter cycle in status proposed."""
    return ParameterCycle(
        code=code,
        name=name,
        priority=0,
        model_id="",
        threshold=0.0,
        amount=0.0,
        drift=0.0,
        null_ratio=0.0,
        feature_name="",
        attempts=0,
        capacity=0,
        status=ParameterCycleStatus.PROPOSED,
    )


class ParameterCycleFactor(Protocol):
    """One step of the parameter cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterCycle, value: float) -> float: ...


@dataclass
class MinimumParameterCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingParameterCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedParameterCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterCycleEngine:
    """Runs the parameter cycle steps in order and keeps a trace of each."""

    steps: list[ParameterCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterCycle) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_cycle_engine(flags: Registry) -> ParameterCycleEngine:
    return ParameterCycleEngine(
        steps=[MinimumParameterCycleAdjuster(minimum=8.1), RoundingParameterCycleAdjuster(step=1.0), FlaggedParameterCycleAdjuster(flags=flags, flag="parameter-cycle-regional", percent=6.5)],
        trace=[],
        floor=1.3,
        ceiling=25150.8,
    )


@dataclass
class ParameterCycleView:
    """How screens and exports show a parameter cycle."""

    code_text: str
    name: str
    priority: str
    model_id: str
    threshold: str
    amount: str
    drift_text: str
    null_ratio_text: str
    feature_name: str
    attempts_text: str
    capacity: str
    status_label: str


def to_parameter_cycle_view(item: ParameterCycle) -> ParameterCycleView:
    return ParameterCycleView(
        code_text=truncate(item.code, 40),
        name=truncate(item.name, 64),
        priority=str(item.priority),
        model_id=truncate(item.model_id, 120),
        threshold=format(item.threshold, ".2f"),
        amount=format(item.amount, ".2f"),
        drift_text=format(item.drift, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        feature_name=item.feature_name,
        attempts_text=str(item.attempts),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_cycle_views(items: list[ParameterCycle]) -> list[ParameterCycleView]:
    views: list[ParameterCycleView] = []
    for item in items:
        views.append(to_parameter_cycle_view(item))
    return views


def sum_parameter_cycle_view(view: ParameterCycleView) -> float:
    parsed_priority = int(view.priority)
    parsed_threshold = float(view.threshold)
    parsed_amount = float(view.amount)
    return float(parsed_priority) + parsed_threshold + parsed_amount


@dataclass
class ParameterCycleReport:
    """Totals of parameter cycles by name."""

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


def build_parameter_cycle_report(title: str, items: list[ParameterCycle], clock: Clock) -> ParameterCycleReport:
    groups: dict[str, list[ParameterCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return ParameterCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_parameter_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def parameter_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_parameter_cycle_code(code: str) -> str:
    """Puts a parameter cycle code in its canonical PC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PC-"):
        return clean
    return f"PC-{clean.replace(' ', '-')}"
