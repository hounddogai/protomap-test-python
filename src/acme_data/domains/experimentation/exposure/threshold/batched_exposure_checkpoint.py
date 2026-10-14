"""Batched exposure checkpoints: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.reservation.metric_policy import MetricPolicy, classify_metric_policy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedExposureCheckpointStatus(StrEnum):
    """Where a batched exposure checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedExposureCheckpoint:
    """The record of a batched exposure checkpoint and its current status."""

    code: str
    title: str
    description: str
    pinned: bool
    label: str
    amount: float
    status: BatchedExposureCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExposureCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedExposureCheckpointStatus) -> bool:
        match self.status:
            case BatchedExposureCheckpointStatus.REQUESTED:
                match next_:
                    case BatchedExposureCheckpointStatus.REVOKED | BatchedExposureCheckpointStatus.EXPIRED:
                        return True
                return False
            case BatchedExposureCheckpointStatus.GRANTED:
                match next_:
                    case BatchedExposureCheckpointStatus.REVOKED | BatchedExposureCheckpointStatus.EXPIRED:
                        return True
                return False
            case BatchedExposureCheckpointStatus.REVOKED:
                return next_ == BatchedExposureCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedExposureCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched exposure checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> BatchedExposureCheckpoint:
        return BatchedExposureCheckpoint(
            code=self.code,
            title=self.title,
            description=self.description,
            pinned=self.pinned,
            label=self.label,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_exposure_checkpoint(code: str, title: str) -> BatchedExposureCheckpoint:
    """Starts a batched exposure checkpoint in status requested."""
    return BatchedExposureCheckpoint(
        code=code,
        title=title,
        description="",
        pinned=False,
        label="",
        amount=0.0,
        status=BatchedExposureCheckpointStatus.REQUESTED,
    )


class BatchedExposureCheckpointRule(Protocol):
    """A rule a batched exposure checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExposureCheckpoint) -> list[str]: ...


@dataclass
class BatchedExposureCheckpointRequiredLabelRule:
    message: str

    def check(self, item: BatchedExposureCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposureCheckpointAmountRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExposureCheckpoint) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExposureCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: BatchedExposureCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposureCheckpointAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: BatchedExposureCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is missing"]
        return []


@dataclass
class BatchedExposureCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: BatchedExposureCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposureCheckpointValidator:
    """Runs every rule of a batched exposure checkpoint."""

    rules: list[BatchedExposureCheckpointRule]

    def validate(self, item: BatchedExposureCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedExposureCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExposureCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_exposure_checkpoint_validator() -> BatchedExposureCheckpointValidator:
    return BatchedExposureCheckpointValidator(
        rules=[BatchedExposureCheckpointRequiredLabelRule(message="batched exposure checkpoint needs an entry"), BatchedExposureCheckpointAmountRangeRule(min=7.9, max=4098.8), BatchedExposureCheckpointCodeLengthRule(max_length=255), BatchedExposureCheckpointAllowedDescriptionRule(allowed=["primary", "default", "capped"]), BatchedExposureCheckpointLabelLengthRule(max_length=3600)],
    )


class BatchedExposureCheckpointAdjuster(Protocol):
    """One step of the batched exposure checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExposureCheckpoint, value: float) -> float: ...


@dataclass
class MinimumBatchedExposureCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExposureCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedExposureCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedExposureCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBatchedExposureCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExposureCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedExposureCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExposureCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleBatchedExposureCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedExposureCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedExposureCheckpointEngine:
    """Runs the batched exposure checkpoint steps in order and keeps a trace of each."""

    steps: list[BatchedExposureCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedExposureCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExposureCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_exposure_checkpoint_engine(flags: Registry) -> BatchedExposureCheckpointEngine:
    return BatchedExposureCheckpointEngine(
        steps=[MinimumBatchedExposureCheckpointAdjuster(minimum=23.8), RoundingBatchedExposureCheckpointAdjuster(step=1.0), FlaggedBatchedExposureCheckpointAdjuster(flags=flags, flag="batched-exposure-checkpoint-manual", percent=3.4), CapBatchedExposureCheckpointAdjuster(cap=40723.0), TitleBatchedExposureCheckpointAdjuster(factors={"retail": 0.74, "east": 1.31})],
        trace=[],
        floor=4.1,
        ceiling=61269.8,
    )


@dataclass
class BatchedExposureCheckpointReport:
    """Totals of batched exposure checkpoints by title."""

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


def build_batched_exposure_checkpoint_report(
    title: str,
    items: list[BatchedExposureCheckpoint],
    clock: Clock,
) -> BatchedExposureCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedExposureCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_exposure_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_exposure_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-exposure-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_exposure_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_metric_policies_for_checkpoint(items: list[MetricPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_batched_exposure_checkpoints_from_policy(items: list[MetricPolicy]) -> list[BatchedExposureCheckpoint]:
    out: list[BatchedExposureCheckpoint] = []
    for item in items:
        derived = new_batched_exposure_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_batched_exposure_checkpoint(item: BatchedExposureCheckpoint) -> str:
    return classify_metric_policy(item.measured_value())
