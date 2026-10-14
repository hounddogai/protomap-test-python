"""Batched retention snapshots: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.targets.primary_purpose_target import PrimaryPurposeTarget
from acme_data.domains.governance.purpose.targets.purpose_assignment import purpose_assignment_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class BatchedRetentionSnapshotStatus(StrEnum):
    """Where a batched retention snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedRetentionSnapshot:
    """The record of a batched retention snapshot and its current status."""

    code: str
    name: str
    cost: float
    ends_at: int
    drift: float
    currency: str
    attributes: dict[str, str]
    revision: int
    margin: float
    status: BatchedRetentionSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionSnapshotStatus) -> bool:
        match self.status:
            case BatchedRetentionSnapshotStatus.PLANNED:
                match next_:
                    case BatchedRetentionSnapshotStatus.COMPLETED:
                        return True
                return False
            case BatchedRetentionSnapshotStatus.SCHEDULED:
                match next_:
                    case BatchedRetentionSnapshotStatus.IN_PROGRESS:
                        return True
                return False
            case BatchedRetentionSnapshotStatus.IN_PROGRESS:
                match next_:
                    case BatchedRetentionSnapshotStatus.COMPLETED | BatchedRetentionSnapshotStatus.CANCELLED:
                        return True
                return False
            case BatchedRetentionSnapshotStatus.COMPLETED:
                return next_ == BatchedRetentionSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedRetentionSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.margin + self.drift, 2)

    def copy(self) -> BatchedRetentionSnapshot:
        return BatchedRetentionSnapshot(
            code=self.code,
            name=self.name,
            cost=self.cost,
            ends_at=self.ends_at,
            drift=self.drift,
            currency=self.currency,
            attributes=self.attributes,
            revision=self.revision,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_retention_snapshot(code: str, name: str) -> BatchedRetentionSnapshot:
    """Starts a batched retention snapshot in status planned."""
    return BatchedRetentionSnapshot(
        code=code,
        name=name,
        cost=0.0,
        ends_at=0,
        drift=0.0,
        currency="",
        attributes={},
        revision=0,
        margin=0.0,
        status=BatchedRetentionSnapshotStatus.PLANNED,
    )


class BatchedRetentionSnapshotRule(Protocol):
    """A rule a batched retention snapshot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRetentionSnapshot) -> list[str]: ...


@dataclass
class BatchedRetentionSnapshotCurrencyLengthRule:
    max_length: int

    def check(self, item: BatchedRetentionSnapshot) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRetentionSnapshotDriftRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRetentionSnapshot) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRetentionSnapshotRequiredCodeRule:
    message: str

    def check(self, item: BatchedRetentionSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionSnapshotValidator:
    """Runs every rule of a batched retention snapshot."""

    rules: list[BatchedRetentionSnapshotRule]

    def validate(self, item: BatchedRetentionSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedRetentionSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRetentionSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_retention_snapshot_validator() -> BatchedRetentionSnapshotValidator:
    return BatchedRetentionSnapshotValidator(
        rules=[BatchedRetentionSnapshotCurrencyLengthRule(max_length=16), BatchedRetentionSnapshotDriftRangeRule(min=1.8, max=2523.6), BatchedRetentionSnapshotRequiredCodeRule(message="batched retention snapshot needs an entry")],
    )


class BatchedRetentionSnapshotStep(Protocol):
    """One step of the batched retention snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRetentionSnapshot, value: float) -> float: ...


@dataclass
class FlaggedBatchedRetentionSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedRetentionSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedRetentionSnapshotDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: BatchedRetentionSnapshot, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PercentBatchedRetentionSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRetentionSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedRetentionSnapshotEngine:
    """Runs the batched retention snapshot steps in order and keeps a trace of each."""

    steps: list[BatchedRetentionSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedRetentionSnapshot) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedRetentionSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_retention_snapshot_engine(flags: Registry) -> BatchedRetentionSnapshotEngine:
    return BatchedRetentionSnapshotEngine(
        steps=[FlaggedBatchedRetentionSnapshotAdjuster(flags=flags, flag="batched-retention-snapshot-pending", percent=-0.7), BatchedRetentionSnapshotDriftOffsetAdjuster(weight=1.64), PercentBatchedRetentionSnapshotAdjuster(percent=5.7)],
        trace=[],
        floor=1.3,
        ceiling=88736.2,
    )


@dataclass
class BatchedRetentionSnapshotView:
    """How screens and exports show a batched retention snapshot."""

    code: str
    name_text: str
    cost_text: str
    ends_at: str
    drift: str
    currency: str
    revision: str
    margin: str
    status_label: str


def to_batched_retention_snapshot_view(item: BatchedRetentionSnapshot) -> BatchedRetentionSnapshotView:
    return BatchedRetentionSnapshotView(
        code=item.code,
        name_text=item.name,
        cost_text=format(item.cost, ".2f"),
        ends_at=str(item.ends_at),
        drift=format(item.drift, ".2f"),
        currency=item.currency,
        revision=str(item.revision),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_retention_snapshot_views(
    items: list[BatchedRetentionSnapshot],
) -> list[BatchedRetentionSnapshotView]:
    views: list[BatchedRetentionSnapshotView] = []
    for item in items:
        views.append(to_batched_retention_snapshot_view(item))
    return views


def sum_batched_retention_snapshot_view(view: BatchedRetentionSnapshotView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_ends_at = int(view.ends_at)
    parsed_drift = float(view.drift)
    return parsed_cost + float(parsed_ends_at) + parsed_drift


def normalize_batched_retention_snapshot_code(code: str) -> str:
    """Puts a batched retention snapshot code in its canonical BRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRS-"):
        return clean
    return f"BRS-{clean.replace(' ', '-')}"


def merge_batched_retention_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_batched_retention_snapshot(score: float) -> str:
    """Names the band a batched retention snapshot score falls in."""
    if score < 13.7:
        return "high"
    if score < 63.9:
        return "watch"
    if score < 88.7:
        return "ok"
    if score < 89.3:
        return "critical"
    return "minimal"


def summarize_primary_purpose_targets_for_snapshot(items: list[PrimaryPurposeTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_batched_retention_snapshots_from_target(
    items: list[PrimaryPurposeTarget],
) -> list[BatchedRetentionSnapshot]:
    out: list[BatchedRetentionSnapshot] = []
    for item in items:
        derived = new_batched_retention_snapshot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_batched_retention_snapshot(item: BatchedRetentionSnapshot) -> float:
    return purpose_assignment_weight(5, True)
