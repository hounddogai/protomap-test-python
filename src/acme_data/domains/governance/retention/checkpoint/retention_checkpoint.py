"""Retention checkpoints: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionCheckpointStatus(StrEnum):
    """Where a retention checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RetentionCheckpoint:
    """One retention checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    starts_at: int
    null_ratio: float
    window_days: int
    dataset_id: str
    quantity: int
    priority: int
    status: RetentionCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionCheckpointStatus) -> bool:
        match self.status:
            case RetentionCheckpointStatus.REQUESTED:
                match next_:
                    case RetentionCheckpointStatus.GRANTED:
                        return True
                return False
            case RetentionCheckpointStatus.GRANTED:
                match next_:
                    case RetentionCheckpointStatus.REVOKED:
                        return True
                return False
            case RetentionCheckpointStatus.REVOKED:
                return next_ == RetentionCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: RetentionCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(float(self.priority) + float(self.quantity), 2)

    def copy(self) -> RetentionCheckpoint:
        return RetentionCheckpoint(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            quantity=self.quantity,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_checkpoint(code: str, name: str) -> RetentionCheckpoint:
    """Starts a retention checkpoint in status requested."""
    return RetentionCheckpoint(
        code=code,
        name=name,
        starts_at=0,
        null_ratio=0.0,
        window_days=0,
        dataset_id="",
        quantity=0,
        priority=0,
        status=RetentionCheckpointStatus.REQUESTED,
    )


class RetentionCheckpointRule(Protocol):
    """A rule a retention checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RetentionCheckpoint) -> list[str]: ...


@dataclass
class RetentionCheckpointWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RetentionCheckpoint) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: RetentionCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: RetentionCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RetentionCheckpoint) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionCheckpointNameLengthRule:
    max_length: int

    def check(self, item: RetentionCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionCheckpointValidator:
    """Runs every rule of a retention checkpoint."""

    rules: list[RetentionCheckpointRule]

    def validate(self, item: RetentionCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_checkpoint_validator() -> RetentionCheckpointValidator:
    return RetentionCheckpointValidator(
        rules=[RetentionCheckpointWindowDaysRangeRule(min=120, max=3600), RetentionCheckpointCodeLengthRule(max_length=86400), RetentionCheckpointCodePrefixRule(prefix="Q"), RetentionCheckpointQuantityRangeRule(min=64, max=80), RetentionCheckpointNameLengthRule(max_length=3600)],
    )


class RetentionCheckpointFactor(Protocol):
    """One step of the retention checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionCheckpoint, value: float) -> float: ...


@dataclass
class RetentionCheckpointNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: RetentionCheckpoint, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingRetentionCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRetentionCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRetentionCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRetentionCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRetentionCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RetentionCheckpointEngine:
    """Runs the retention checkpoint steps in order and keeps a trace of each."""

    steps: list[RetentionCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionCheckpoint) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_checkpoint_engine(flags: Registry) -> RetentionCheckpointEngine:
    return RetentionCheckpointEngine(
        steps=[RetentionCheckpointNullRatioOffsetAdjuster(weight=0.3), RoundingRetentionCheckpointAdjuster(step=0.25), FlaggedRetentionCheckpointAdjuster(flags=flags, flag="retention-checkpoint-fallback", percent=7.3), PercentRetentionCheckpointAdjuster(percent=-23.5), MinimumRetentionCheckpointAdjuster(minimum=19.6), TieredRetentionCheckpointAdjuster(bounds=[1829.0, 3920.0], rates=[0.85, 1.08])],
        trace=[],
        floor=3.2,
        ceiling=20353.6,
    )


@dataclass
class RetentionCheckpointView:
    """How screens and exports show a retention checkpoint."""

    code_text: str
    name_text: str
    starts_at: str
    null_ratio: str
    window_days: str
    dataset_id: str
    quantity: str
    priority: str
    status_label: str


def to_retention_checkpoint_view(item: RetentionCheckpoint) -> RetentionCheckpointView:
    return RetentionCheckpointView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        starts_at=str(item.starts_at),
        null_ratio=format(item.null_ratio, ".2f"),
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        quantity=str(item.quantity),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_retention_checkpoint_views(items: list[RetentionCheckpoint]) -> list[RetentionCheckpointView]:
    views: list[RetentionCheckpointView] = []
    for item in items:
        views.append(to_retention_checkpoint_view(item))
    return views


def sum_retention_checkpoint_view(view: RetentionCheckpointView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_null_ratio = float(view.null_ratio)
    parsed_window_days = int(view.window_days)
    return float(parsed_starts_at) + parsed_null_ratio + float(parsed_window_days)


@dataclass
class RetentionCheckpointReport:
    """Totals of retention checkpoints by name."""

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


def build_retention_checkpoint_report(
    title: str,
    items: list[RetentionCheckpoint],
    clock: Clock,
) -> RetentionCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return RetentionCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_retention_checkpoint_code(code: str) -> str:
    """Puts a retention checkpoint code in its canonical RC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RC-"):
        return clean
    return f"RC-{clean.replace(' ', '-')}"


def retention_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90190.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90190.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_retention_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
