"""Snapshot batches: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SnapshotBatchStatus(StrEnum):
    """Where a snapshot batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotBatch:
    """A snapshot batch as the snapshot team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    contact_email: str
    partition: str
    ceiling: float
    approved: bool
    limit: int
    owner_team: str
    segment: str
    status: SnapshotBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotBatchStatus) -> bool:
        match self.status:
            case SnapshotBatchStatus.OPEN:
                match next_:
                    case SnapshotBatchStatus.RESOLVED:
                        return True
                return False
            case SnapshotBatchStatus.IN_REVIEW:
                return next_ == SnapshotBatchStatus.REOPENED or next_ == SnapshotBatchStatus.ARCHIVED
            case SnapshotBatchStatus.RESOLVED:
                match next_:
                    case SnapshotBatchStatus.REOPENED | SnapshotBatchStatus.ARCHIVED:
                        return True
                return False
            case SnapshotBatchStatus.REOPENED:
                return next_ == SnapshotBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: SnapshotBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.limit) - self.ceiling, 2)

    def copy(self) -> SnapshotBatch:
        return SnapshotBatch(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            contact_email=self.contact_email,
            partition=self.partition,
            ceiling=self.ceiling,
            approved=self.approved,
            limit=self.limit,
            owner_team=self.owner_team,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_snapshot_batch(code: str, label: str) -> SnapshotBatch:
    """Starts a snapshot batch in status open."""
    return SnapshotBatch(
        code=code,
        label=label,
        attributes={},
        contact_email="",
        partition="",
        ceiling=0.0,
        approved=False,
        limit=0,
        owner_team="",
        segment="",
        status=SnapshotBatchStatus.OPEN,
    )


class SnapshotBatchRule(Protocol):
    """A rule a snapshot batch must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotBatch) -> list[str]: ...


@dataclass
class SnapshotBatchAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SnapshotBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class SnapshotBatchCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotBatch) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class SnapshotBatchRequiredPartitionRule:
    message: str

    def check(self, item: SnapshotBatch) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotBatchApprovedGuardRule:
    limit: float

    def check(self, item: SnapshotBatch) -> list[str]:
        if item.approved and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while approved"]
        return []


@dataclass
class SnapshotBatchValidator:
    """Runs every rule of a snapshot batch."""

    rules: list[SnapshotBatchRule]

    def validate(self, item: SnapshotBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_batch_validator() -> SnapshotBatchValidator:
    return SnapshotBatchValidator(
        rules=[SnapshotBatchAllowedLabelRule(allowed=[]), SnapshotBatchCeilingRangeRule(min=7.4, max=4082.6), SnapshotBatchRequiredPartitionRule(message="snapshot batch needs an entry"), SnapshotBatchApprovedGuardRule(limit=6.5)],
    )


class SnapshotBatchStep(Protocol):
    """One step of the snapshot batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotBatch, value: float) -> float: ...


@dataclass
class MinimumSnapshotBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSnapshotBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSnapshotBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SnapshotBatchEngine:
    """Runs the snapshot batch steps in order and keeps a trace of each."""

    steps: list[SnapshotBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SnapshotBatch) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_snapshot_batch_engine() -> SnapshotBatchEngine:
    return SnapshotBatchEngine(
        steps=[MinimumSnapshotBatchAdjuster(minimum=25.9), CapSnapshotBatchAdjuster(cap=29424.0), TieredSnapshotBatchAdjuster(bounds=[2622.0, 2956.0, 3470.0, 6585.0], rates=[1.13, 1.06, 1.03, 1.19])],
        trace=[],
        floor=3.8,
        ceiling=40034.5,
    )


def normalize_snapshot_batch_code(code: str) -> str:
    """Puts a snapshot batch code in its canonical SB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SB-"):
        return clean
    return f"SB-{clean.replace(' ', '-')}"


def snapshot_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_snapshot_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
