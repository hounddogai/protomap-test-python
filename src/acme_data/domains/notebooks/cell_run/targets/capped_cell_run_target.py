"""Capped cell run targets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCellRunTargetStatus(StrEnum):
    """Where a capped cell run target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedCellRunTarget:
    """The record of a capped cell run target and its current status."""

    code: str
    label: str
    starts_at: int
    margin: float
    accuracy: float
    retries: int
    status: CappedCellRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCellRunTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedCellRunTargetStatus) -> bool:
        match self.status:
            case CappedCellRunTargetStatus.PROPOSED:
                match next_:
                    case CappedCellRunTargetStatus.REJECTED:
                        return True
                return False
            case CappedCellRunTargetStatus.APPROVED:
                return next_ == CappedCellRunTargetStatus.REJECTED or next_ == CappedCellRunTargetStatus.WITHDRAWN
            case CappedCellRunTargetStatus.REJECTED:
                return next_ == CappedCellRunTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedCellRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cell run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped cell run target'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.starts_at) + self.accuracy, 2)

    def copy(self) -> CappedCellRunTarget:
        return CappedCellRunTarget(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            margin=self.margin,
            accuracy=self.accuracy,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_cell_run_target(code: str, label: str) -> CappedCellRunTarget:
    """Starts a capped cell run target in status proposed."""
    return CappedCellRunTarget(
        code=code,
        label=label,
        starts_at=0,
        margin=0.0,
        accuracy=0.0,
        retries=0,
        status=CappedCellRunTargetStatus.PROPOSED,
    )


class CappedCellRunTargetRule(Protocol):
    """A rule a capped cell run target must pass. Check returns its problems, or none."""

    def check(self, item: CappedCellRunTarget) -> list[str]: ...


@dataclass
class CappedCellRunTargetLabelLengthRule:
    max_length: int

    def check(self, item: CappedCellRunTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunTargetRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CappedCellRunTarget) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCellRunTargetMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedCellRunTarget) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCellRunTargetValidator:
    """Runs every rule of a capped cell run target."""

    rules: list[CappedCellRunTargetRule]

    def validate(self, item: CappedCellRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCellRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCellRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cell_run_target_validator() -> CappedCellRunTargetValidator:
    return CappedCellRunTargetValidator(
        rules=[CappedCellRunTargetLabelLengthRule(max_length=64), CappedCellRunTargetRetriesRangeRule(min=16, max=3600), CappedCellRunTargetMarginRangeRule(min=9.5, max=2618.6)],
    )


class CappedCellRunTargetFactor(Protocol):
    """One step of the capped cell run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCellRunTarget, value: float) -> float: ...


@dataclass
class PercentCappedCellRunTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCellRunTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelCappedCellRunTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedCellRunTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedCellRunTargetMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: CappedCellRunTarget, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CappedCellRunTargetEngine:
    """Runs the capped cell run target steps in order and keeps a trace of each."""

    steps: list[CappedCellRunTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCellRunTarget) -> float:
        current = item.net_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCellRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_cell_run_target_engine() -> CappedCellRunTargetEngine:
    return CappedCellRunTargetEngine(
        steps=[PercentCappedCellRunTargetAdjuster(percent=2.9), LabelCappedCellRunTargetAdjuster(factors={"west": 0.8, "retail": 1.16, "south": 1.37}), CappedCellRunTargetMarginOffsetAdjuster(weight=0.33)],
        trace=[],
        floor=2.9,
        ceiling=25046.4,
    )


@dataclass
class CappedCellRunTargetView:
    """How screens and exports show a capped cell run target."""

    code: str
    label: str
    starts_at: str
    margin: str
    accuracy: str
    retries: str
    status_label: str


def to_capped_cell_run_target_view(item: CappedCellRunTarget) -> CappedCellRunTargetView:
    return CappedCellRunTargetView(
        code=item.code,
        label=item.label,
        starts_at=str(item.starts_at),
        margin=format(item.margin, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_capped_cell_run_target_views(items: list[CappedCellRunTarget]) -> list[CappedCellRunTargetView]:
    views: list[CappedCellRunTargetView] = []
    for item in items:
        views.append(to_capped_cell_run_target_view(item))
    return views


def sum_capped_cell_run_target_view(view: CappedCellRunTargetView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_margin = float(view.margin)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_starts_at) + parsed_margin + parsed_accuracy


@dataclass
class CappedCellRunTargetReport:
    """Totals of capped cell run targets by label."""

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


def build_capped_cell_run_target_report(
    title: str,
    items: list[CappedCellRunTarget],
    clock: Clock,
) -> CappedCellRunTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedCellRunTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_capped_cell_run_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cell-run-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_cell_run_target_code(code: str) -> str:
    """Puts a capped cell run target code in its canonical CCRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCRT-"):
        return clean
    return f"CCRT-{clean.replace(' ', '-')}"
