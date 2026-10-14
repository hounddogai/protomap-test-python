"""Evaluation checkpoints: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationCheckpointStatus(StrEnum):
    """Where a evaluation checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class EvaluationCheckpoint:
    """A evaluation checkpoint as the evaluation team keeps it."""

    code: str
    title: str
    active: bool
    row_count: int
    updated_at: int
    pinned: bool
    locale: str
    starts_at: int
    null_ratio: float
    approved: bool
    label: str
    status: EvaluationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: EvaluationCheckpointStatus) -> bool:
        match self.status:
            case EvaluationCheckpointStatus.PROPOSED:
                return next_ == EvaluationCheckpointStatus.APPROVED
            case EvaluationCheckpointStatus.APPROVED:
                match next_:
                    case EvaluationCheckpointStatus.REJECTED:
                        return True
                return False
            case EvaluationCheckpointStatus.REJECTED:
                return next_ == EvaluationCheckpointStatus.WITHDRAWN
        return False

    def move_to(self, next_: EvaluationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.starts_at) + self.null_ratio, 2)

    def copy(self) -> EvaluationCheckpoint:
        return EvaluationCheckpoint(
            code=self.code,
            title=self.title,
            active=self.active,
            row_count=self.row_count,
            updated_at=self.updated_at,
            pinned=self.pinned,
            locale=self.locale,
            starts_at=self.starts_at,
            null_ratio=self.null_ratio,
            approved=self.approved,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_evaluation_checkpoint(code: str, title: str) -> EvaluationCheckpoint:
    """Starts a evaluation checkpoint in status proposed."""
    return EvaluationCheckpoint(
        code=code,
        title=title,
        active=False,
        row_count=0,
        updated_at=0,
        pinned=False,
        locale="",
        starts_at=0,
        null_ratio=0.0,
        approved=False,
        label="",
        status=EvaluationCheckpointStatus.PROPOSED,
    )


class EvaluationCheckpointRule(Protocol):
    """A rule a evaluation checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationCheckpoint) -> list[str]: ...


@dataclass
class EvaluationCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationCheckpointStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationCheckpoint) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class EvaluationCheckpointRequiredTitleRule:
    message: str

    def check(self, item: EvaluationCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationCheckpointRowCountRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationCheckpoint) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationCheckpointActiveGuardRule:
    limit: int

    def check(self, item: EvaluationCheckpoint) -> list[str]:
        if item.active and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while active"]
        return []


@dataclass
class EvaluationCheckpointRequiredCodeRule:
    message: str

    def check(self, item: EvaluationCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationCheckpointValidator:
    """Runs every rule of a evaluation checkpoint."""

    rules: list[EvaluationCheckpointRule]

    def validate(self, item: EvaluationCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_checkpoint_validator() -> EvaluationCheckpointValidator:
    return EvaluationCheckpointValidator(
        rules=[EvaluationCheckpointCodeLengthRule(max_length=3600), EvaluationCheckpointStartsAtRangeRule(min=16, max=32), EvaluationCheckpointRequiredTitleRule(message="evaluation checkpoint needs this field"), EvaluationCheckpointRowCountRangeRule(min=16, max=120), EvaluationCheckpointActiveGuardRule(limit=255), EvaluationCheckpointRequiredCodeRule(message="evaluation checkpoint needs a value")],
    )


class EvaluationCheckpointStep(Protocol):
    """One step of the evaluation checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationCheckpoint, value: float) -> float: ...


@dataclass
class TieredEvaluationCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingEvaluationCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class EvaluationCheckpointStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: EvaluationCheckpoint, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapEvaluationCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentEvaluationCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationCheckpointEngine:
    """Runs the evaluation checkpoint steps in order and keeps a trace of each."""

    steps: list[EvaluationCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: EvaluationCheckpoint) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[EvaluationCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_evaluation_checkpoint_engine() -> EvaluationCheckpointEngine:
    return EvaluationCheckpointEngine(
        steps=[TieredEvaluationCheckpointAdjuster(bounds=[4528.0, 8113.0, 8903.0, 9567.0], rates=[0.88, 1.02, 1.14, 0.97]), RoundingEvaluationCheckpointAdjuster(step=1.0), EvaluationCheckpointStartsAtOffsetAdjuster(weight=1.21), CapEvaluationCheckpointAdjuster(cap=5767.0), PercentEvaluationCheckpointAdjuster(percent=-16.7)],
        trace=[],
        floor=1.1,
        ceiling=13706.6,
    )


@dataclass
class EvaluationCheckpointReport:
    """Totals of evaluation checkpoints by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_evaluation_checkpoint_report(
    title: str,
    items: list[EvaluationCheckpoint],
    clock: Clock,
) -> EvaluationCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def evaluation_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_evaluation_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_evaluation_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
