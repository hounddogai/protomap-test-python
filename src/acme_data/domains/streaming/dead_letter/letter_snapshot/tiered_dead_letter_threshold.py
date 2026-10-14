"""Tiered dead letter thresholds: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredDeadLetterThresholdStatus(StrEnum):
    """Where a tiered dead letter threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredDeadLetterThreshold:
    """The record of a tiered dead letter threshold and its current status."""

    code: str
    label: str
    source: str
    visible: bool
    limit: int
    rate: float
    starts_at: int
    region: str
    weight: float
    status: TieredDeadLetterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDeadLetterThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredDeadLetterThresholdStatus) -> bool:
        match self.status:
            case TieredDeadLetterThresholdStatus.IDLE:
                return next_ == TieredDeadLetterThresholdStatus.WARMING or next_ == TieredDeadLetterThresholdStatus.STOPPED
            case TieredDeadLetterThresholdStatus.WARMING:
                match next_:
                    case TieredDeadLetterThresholdStatus.READY | TieredDeadLetterThresholdStatus.STOPPED:
                        return True
                return False
            case TieredDeadLetterThresholdStatus.READY:
                match next_:
                    case TieredDeadLetterThresholdStatus.DRAINING | TieredDeadLetterThresholdStatus.STOPPED:
                        return True
                return False
            case TieredDeadLetterThresholdStatus.DRAINING:
                match next_:
                    case TieredDeadLetterThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDeadLetterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered dead letter threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered dead letter threshold'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.limit) - self.rate, 2)

    def copy(self) -> TieredDeadLetterThreshold:
        return TieredDeadLetterThreshold(
            code=self.code,
            label=self.label,
            source=self.source,
            visible=self.visible,
            limit=self.limit,
            rate=self.rate,
            starts_at=self.starts_at,
            region=self.region,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_dead_letter_threshold(code: str, label: str) -> TieredDeadLetterThreshold:
    """Starts a tiered dead letter threshold in status idle."""
    return TieredDeadLetterThreshold(
        code=code,
        label=label,
        source="",
        visible=False,
        limit=0,
        rate=0.0,
        starts_at=0,
        region="",
        weight=0.0,
        status=TieredDeadLetterThresholdStatus.IDLE,
    )


class TieredDeadLetterThresholdRule(Protocol):
    """A rule a tiered dead letter threshold must pass. Check returns its problems, or none."""

    def check(self, item: TieredDeadLetterThreshold) -> list[str]: ...


@dataclass
class TieredDeadLetterThresholdLabelLengthRule:
    max_length: int

    def check(self, item: TieredDeadLetterThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDeadLetterThresholdRegionLengthRule:
    max_length: int

    def check(self, item: TieredDeadLetterThreshold) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDeadLetterThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredDeadLetterThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class TieredDeadLetterThresholdValidator:
    """Runs every rule of a tiered dead letter threshold."""

    rules: list[TieredDeadLetterThresholdRule]

    def validate(self, item: TieredDeadLetterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredDeadLetterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDeadLetterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_dead_letter_threshold_validator() -> TieredDeadLetterThresholdValidator:
    return TieredDeadLetterThresholdValidator(
        rules=[TieredDeadLetterThresholdLabelLengthRule(max_length=1000), TieredDeadLetterThresholdRegionLengthRule(max_length=120), TieredDeadLetterThresholdAllowedCodeRule(allowed=["rolling"])],
    )


class TieredDeadLetterThresholdStep(Protocol):
    """One step of the tiered dead letter threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDeadLetterThreshold, value: float) -> float: ...


@dataclass
class RoundingTieredDeadLetterThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredDeadLetterThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredDeadLetterThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredDeadLetterThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeadLetterThresholdRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredDeadLetterThreshold, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredDeadLetterThresholdEngine:
    """Runs the tiered dead letter threshold steps in order and keeps a trace of each."""

    steps: list[TieredDeadLetterThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredDeadLetterThreshold) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[TieredDeadLetterThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_dead_letter_threshold_engine() -> TieredDeadLetterThresholdEngine:
    return TieredDeadLetterThresholdEngine(
        steps=[RoundingTieredDeadLetterThresholdAdjuster(step=1.0), PercentTieredDeadLetterThresholdAdjuster(percent=11.4), TieredDeadLetterThresholdRateOffsetAdjuster(weight=0.4)],
        trace=[],
        floor=0.3,
        ceiling=12679.7,
    )


@dataclass
class TieredDeadLetterThresholdView:
    """How screens and exports show a tiered dead letter threshold."""

    code: str
    label: str
    source_text: str
    visible: str
    limit_text: str
    rate: str
    starts_at_text: str
    region_text: str
    weight_text: str
    status_label: str


def to_tiered_dead_letter_threshold_view(item: TieredDeadLetterThreshold) -> TieredDeadLetterThresholdView:
    return TieredDeadLetterThresholdView(
        code=truncate(item.code, 64),
        label=item.label,
        source_text=item.source,
        visible=f"{item.visible}",
        limit_text=str(item.limit),
        rate=format(item.rate, ".2f"),
        starts_at_text=str(item.starts_at),
        region_text=truncate(item.region, 40),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_dead_letter_threshold_views(
    items: list[TieredDeadLetterThreshold],
) -> list[TieredDeadLetterThresholdView]:
    views: list[TieredDeadLetterThresholdView] = []
    for item in items:
        views.append(to_tiered_dead_letter_threshold_view(item))
    return views


def sum_tiered_dead_letter_threshold_view(view: TieredDeadLetterThresholdView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_rate = float(view.rate)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_limit) + parsed_rate + float(parsed_starts_at)


@dataclass
class TieredDeadLetterThresholdReport:
    """Totals of tiered dead letter thresholds by source."""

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


def build_tiered_dead_letter_threshold_report(
    title: str,
    items: list[TieredDeadLetterThreshold],
    clock: Clock,
) -> TieredDeadLetterThresholdReport:
    groups: dict[str, list[TieredDeadLetterThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredDeadLetterThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return TieredDeadLetterThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_dead_letter_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60257.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60257.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_dead_letter_threshold(score: float) -> str:
    """Names the band a tiered dead letter threshold score falls in."""
    if score < 66.0:
        return "high"
    if score < 87.3:
        return "medium"
    if score < 94.4:
        return "low"
    return "ok"
