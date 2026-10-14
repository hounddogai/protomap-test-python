"""Batched feature view snapshots: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_milestone.lenient_rollback_milestone import (
    LenientRollbackMilestone,
    lenient_rollback_milestone_bucket,
)
from acme_data.domains.mlops.training_run.assignment.lenient_training_run_assignment import (
    LenientTrainingRunAssignment,
)
from acme_data.domains.mlops.training_run.assignment.tiered_training_run_override import (
    tiered_training_run_override_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedFeatureViewSnapshotStatus(StrEnum):
    """Where a batched feature view snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedFeatureViewSnapshot:
    """A batched feature view snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    checksum: str
    sample_rate: float
    revision: int
    status: BatchedFeatureViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedFeatureViewSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedFeatureViewSnapshotStatus) -> bool:
        match self.status:
            case BatchedFeatureViewSnapshotStatus.PLANNED:
                return next_ == BatchedFeatureViewSnapshotStatus.COMPLETED
            case BatchedFeatureViewSnapshotStatus.SCHEDULED:
                return next_ == BatchedFeatureViewSnapshotStatus.COMPLETED
            case BatchedFeatureViewSnapshotStatus.IN_PROGRESS:
                return next_ == BatchedFeatureViewSnapshotStatus.CANCELLED
            case BatchedFeatureViewSnapshotStatus.COMPLETED:
                match next_:
                    case BatchedFeatureViewSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedFeatureViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched feature view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(self.sample_rate - float(self.revision), 2)

    def copy(self) -> BatchedFeatureViewSnapshot:
        return BatchedFeatureViewSnapshot(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_feature_view_snapshot(code: str, name: str) -> BatchedFeatureViewSnapshot:
    """Starts a batched feature view snapshot in status planned."""
    return BatchedFeatureViewSnapshot(
        code=code,
        name=name,
        grace_days=0,
        checksum="",
        sample_rate=0.0,
        revision=0,
        status=BatchedFeatureViewSnapshotStatus.PLANNED,
    )


class BatchedFeatureViewSnapshotRule(Protocol):
    """A rule a batched feature view snapshot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedFeatureViewSnapshot) -> list[str]: ...


@dataclass
class BatchedFeatureViewSnapshotNameLengthRule:
    max_length: int

    def check(self, item: BatchedFeatureViewSnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedFeatureViewSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: BatchedFeatureViewSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedFeatureViewSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: BatchedFeatureViewSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedFeatureViewSnapshotRequiredNameRule:
    message: str

    def check(self, item: BatchedFeatureViewSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedFeatureViewSnapshotValidator:
    """Runs every rule of a batched feature view snapshot."""

    rules: list[BatchedFeatureViewSnapshotRule]

    def validate(self, item: BatchedFeatureViewSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedFeatureViewSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedFeatureViewSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_feature_view_snapshot_validator() -> BatchedFeatureViewSnapshotValidator:
    return BatchedFeatureViewSnapshotValidator(
        rules=[BatchedFeatureViewSnapshotNameLengthRule(max_length=3600), BatchedFeatureViewSnapshotCodeLengthRule(max_length=120), BatchedFeatureViewSnapshotCodePrefixRule(prefix="ACM"), BatchedFeatureViewSnapshotRequiredNameRule(message="batched feature view snapshot needs this field")],
    )


@dataclass
class BatchedFeatureViewSnapshotReport:
    """Totals of batched feature view snapshots by name."""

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


def build_batched_feature_view_snapshot_report(
    title: str,
    items: list[BatchedFeatureViewSnapshot],
    clock: Clock,
) -> BatchedFeatureViewSnapshotReport:
    groups: dict[str, list[BatchedFeatureViewSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedFeatureViewSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return BatchedFeatureViewSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_feature_view_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85945.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85945.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_batched_feature_view_snapshot_code(code: str) -> str:
    """Puts a batched feature view snapshot code in its canonical BFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BFVS-"):
        return clean
    return f"BFVS-{clean.replace(' ', '-')}"


def probe_batched_feature_view_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-feature-view-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_feature_view_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_lenient_rollback_milestones_for_snapshot(items: list[LenientRollbackMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_batched_feature_view_snapshots_from_milestone(
    items: list[LenientRollbackMilestone],
) -> list[BatchedFeatureViewSnapshot]:
    out: list[BatchedFeatureViewSnapshot] = []
    for item in items:
        derived = new_batched_feature_view_snapshot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_batched_feature_view_snapshot(item: BatchedFeatureViewSnapshot) -> str:
    return lenient_rollback_milestone_bucket(item.net_load())


def summarize_lenient_training_run_assignments_for_snapshot(
    items: list[LenientTrainingRunAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_batched_feature_view_snapshots_from_assignment(
    items: list[LenientTrainingRunAssignment],
) -> list[BatchedFeatureViewSnapshot]:
    out: list[BatchedFeatureViewSnapshot] = []
    for item in items:
        derived = new_batched_feature_view_snapshot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_batched_feature_view_snapshot(item: BatchedFeatureViewSnapshot) -> str:
    return tiered_training_run_override_bucket(item.net_load())
