"""Fallback glossary term checkpoints: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackGlossaryTermCheckpointStatus(StrEnum):
    """Where a fallback glossary term checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackGlossaryTermCheckpoint:
    """The record of a fallback glossary term checkpoint and its current status."""

    code: str
    label: str
    partition: str
    freshness_hours: int
    batch_size: int
    threshold: float
    revision: int
    status: FallbackGlossaryTermCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGlossaryTermCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackGlossaryTermCheckpointStatus) -> bool:
        match self.status:
            case FallbackGlossaryTermCheckpointStatus.PLANNED:
                match next_:
                    case FallbackGlossaryTermCheckpointStatus.COMPLETED | FallbackGlossaryTermCheckpointStatus.CANCELLED:
                        return True
                return False
            case FallbackGlossaryTermCheckpointStatus.SCHEDULED:
                match next_:
                    case FallbackGlossaryTermCheckpointStatus.COMPLETED:
                        return True
                return False
            case FallbackGlossaryTermCheckpointStatus.IN_PROGRESS:
                match next_:
                    case FallbackGlossaryTermCheckpointStatus.COMPLETED:
                        return True
                return False
            case FallbackGlossaryTermCheckpointStatus.COMPLETED:
                match next_:
                    case FallbackGlossaryTermCheckpointStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackGlossaryTermCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback glossary term checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(float(self.revision) * float(self.freshness_hours), 2)

    def copy(self) -> FallbackGlossaryTermCheckpoint:
        return FallbackGlossaryTermCheckpoint(
            code=self.code,
            label=self.label,
            partition=self.partition,
            freshness_hours=self.freshness_hours,
            batch_size=self.batch_size,
            threshold=self.threshold,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_glossary_term_checkpoint(code: str, label: str) -> FallbackGlossaryTermCheckpoint:
    """Starts a fallback glossary term checkpoint in status planned."""
    return FallbackGlossaryTermCheckpoint(
        code=code,
        label=label,
        partition="",
        freshness_hours=0,
        batch_size=0,
        threshold=0.0,
        revision=0,
        status=FallbackGlossaryTermCheckpointStatus.PLANNED,
    )


class FallbackGlossaryTermCheckpointRule(Protocol):
    """A rule a fallback glossary term checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGlossaryTermCheckpoint) -> list[str]: ...


@dataclass
class FallbackGlossaryTermCheckpointThresholdRangeRule:
    min: float
    max: float

    def check(self, item: FallbackGlossaryTermCheckpoint) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGlossaryTermCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: FallbackGlossaryTermCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackGlossaryTermCheckpointBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackGlossaryTermCheckpoint) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGlossaryTermCheckpointPartitionLengthRule:
    max_length: int

    def check(self, item: FallbackGlossaryTermCheckpoint) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGlossaryTermCheckpointValidator:
    """Runs every rule of a fallback glossary term checkpoint."""

    rules: list[FallbackGlossaryTermCheckpointRule]

    def validate(self, item: FallbackGlossaryTermCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackGlossaryTermCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGlossaryTermCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_glossary_term_checkpoint_validator() -> FallbackGlossaryTermCheckpointValidator:
    return FallbackGlossaryTermCheckpointValidator(
        rules=[FallbackGlossaryTermCheckpointThresholdRangeRule(min=8.6, max=2047.4), FallbackGlossaryTermCheckpointCodePrefixRule(prefix="Q"), FallbackGlossaryTermCheckpointBatchSizeRangeRule(min=1000, max=86400), FallbackGlossaryTermCheckpointPartitionLengthRule(max_length=64)],
    )


class FallbackGlossaryTermCheckpointAdjuster(Protocol):
    """One step of the fallback glossary term checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackGlossaryTermCheckpoint, value: float) -> float: ...


@dataclass
class TieredFallbackGlossaryTermCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackGlossaryTermCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackGlossaryTermCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackGlossaryTermCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackGlossaryTermCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackGlossaryTermCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelFallbackGlossaryTermCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackGlossaryTermCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackGlossaryTermCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackGlossaryTermCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackGlossaryTermCheckpointThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: FallbackGlossaryTermCheckpoint, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class FallbackGlossaryTermCheckpointEngine:
    """Runs the fallback glossary term checkpoint steps in order and keeps a trace of each."""

    steps: list[FallbackGlossaryTermCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackGlossaryTermCheckpoint) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackGlossaryTermCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_glossary_term_checkpoint_engine() -> FallbackGlossaryTermCheckpointEngine:
    return FallbackGlossaryTermCheckpointEngine(
        steps=[TieredFallbackGlossaryTermCheckpointAdjuster(bounds=[1200.0, 6700.0], rates=[0.84, 0.84]), CapFallbackGlossaryTermCheckpointAdjuster(cap=6352.0), MinimumFallbackGlossaryTermCheckpointAdjuster(minimum=4.2), LabelFallbackGlossaryTermCheckpointAdjuster(factors={"central": 1.34, "east": 1.28, "online": 0.93}), PercentFallbackGlossaryTermCheckpointAdjuster(percent=-24.5), FallbackGlossaryTermCheckpointThresholdOffsetAdjuster(weight=1.9)],
        trace=[],
        floor=2.3,
        ceiling=13764.4,
    )


@dataclass
class FallbackGlossaryTermCheckpointReport:
    """Totals of fallback glossary term checkpoints by label."""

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


def build_fallback_glossary_term_checkpoint_report(
    title: str,
    items: list[FallbackGlossaryTermCheckpoint],
    clock: Clock,
) -> FallbackGlossaryTermCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackGlossaryTermCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_glossary_term_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_fallback_glossary_term_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
