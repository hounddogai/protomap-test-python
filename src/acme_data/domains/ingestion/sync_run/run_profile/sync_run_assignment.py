"""Sync run assignments: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_adjustment.legacy_throttle_adjustment import (
    legacy_throttle_adjustment_weight,
)
from acme_data.domains.ingestion.throttle.throttle_adjustment.legacy_throttle_score import LegacyThrottleScore
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SyncRunAssignmentStatus(StrEnum):
    """Where a sync run assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunAssignment:
    """The record of a sync run assignment and its current status."""

    code: str
    title: str
    null_ratio: float
    archived: bool
    feature_name: str
    bytes_scanned: int
    freshness_hours: int
    job_id: str
    cost: float
    created_at: int
    notes: str
    status: SyncRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunAssignmentStatus) -> bool:
        match self.status:
            case SyncRunAssignmentStatus.IDLE:
                return next_ == SyncRunAssignmentStatus.READY or next_ == SyncRunAssignmentStatus.DRAINING
            case SyncRunAssignmentStatus.WARMING:
                return next_ == SyncRunAssignmentStatus.STOPPED
            case SyncRunAssignmentStatus.READY:
                match next_:
                    case SyncRunAssignmentStatus.DRAINING | SyncRunAssignmentStatus.STOPPED:
                        return True
                return False
            case SyncRunAssignmentStatus.DRAINING:
                return next_ == SyncRunAssignmentStatus.STOPPED
        return False

    def move_to(self, next_: SyncRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'sync run assignment'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.null_ratio + self.cost, 2)

    def copy(self) -> SyncRunAssignment:
        return SyncRunAssignment(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            archived=self.archived,
            feature_name=self.feature_name,
            bytes_scanned=self.bytes_scanned,
            freshness_hours=self.freshness_hours,
            job_id=self.job_id,
            cost=self.cost,
            created_at=self.created_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_sync_run_assignment(code: str, title: str) -> SyncRunAssignment:
    """Starts a sync run assignment in status idle."""
    return SyncRunAssignment(
        code=code,
        title=title,
        null_ratio=0.0,
        archived=False,
        feature_name="",
        bytes_scanned=0,
        freshness_hours=0,
        job_id="",
        cost=0.0,
        created_at=0,
        notes="",
        status=SyncRunAssignmentStatus.IDLE,
    )


class SyncRunAssignmentRule(Protocol):
    """A rule a sync run assignment must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunAssignment) -> list[str]: ...


@dataclass
class SyncRunAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SyncRunAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class SyncRunAssignmentArchivedGuardRule:
    limit: float

    def check(self, item: SyncRunAssignment) -> list[str]:
        if item.archived and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while archived"]
        return []


@dataclass
class SyncRunAssignmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: SyncRunAssignment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunAssignmentJobIdLengthRule:
    max_length: int

    def check(self, item: SyncRunAssignment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunAssignmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunAssignment) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class SyncRunAssignmentValidator:
    """Runs every rule of a sync run assignment."""

    rules: list[SyncRunAssignmentRule]

    def validate(self, item: SyncRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_assignment_validator() -> SyncRunAssignmentValidator:
    return SyncRunAssignmentValidator(
        rules=[SyncRunAssignmentAllowedTitleRule(allowed=[]), SyncRunAssignmentArchivedGuardRule(limit=7.5), SyncRunAssignmentFeatureNameLengthRule(max_length=120), SyncRunAssignmentJobIdLengthRule(max_length=120), SyncRunAssignmentBytesScannedRangeRule(min=80, max=120)],
    )


class SyncRunAssignmentStep(Protocol):
    """One step of the sync run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunAssignment, value: float) -> float: ...


@dataclass
class MinimumSyncRunAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSyncRunAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSyncRunAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSyncRunAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SyncRunAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSyncRunAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunAssignmentEngine:
    """Runs the sync run assignment steps in order and keeps a trace of each."""

    steps: list[SyncRunAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunAssignment) -> float:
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

    def evaluate_all(self, items: list[SyncRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_assignment_engine() -> SyncRunAssignmentEngine:
    return SyncRunAssignmentEngine(
        steps=[MinimumSyncRunAssignmentAdjuster(minimum=34.6), CapSyncRunAssignmentAdjuster(cap=40660.0), PercentSyncRunAssignmentAdjuster(percent=-5.5), TitleSyncRunAssignmentAdjuster(factors={"east": 1.38}), TieredSyncRunAssignmentAdjuster(bounds=[202.0, 1243.0, 1965.0, 4283.0], rates=[1.1, 0.87, 0.81, 1.19])],
        trace=[],
        floor=0.7,
        ceiling=88693.6,
    )


@dataclass
class SyncRunAssignmentView:
    """How screens and exports show a sync run assignment."""

    code: str
    title_text: str
    null_ratio: str
    archived: str
    feature_name_text: str
    bytes_scanned: str
    freshness_hours: str
    job_id_text: str
    cost: str
    created_at: str
    notes_text: str
    status_label: str


def to_sync_run_assignment_view(item: SyncRunAssignment) -> SyncRunAssignmentView:
    return SyncRunAssignmentView(
        code=item.code,
        title_text=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        archived=f"{item.archived}",
        feature_name_text=truncate(item.feature_name, 120),
        bytes_scanned=str(item.bytes_scanned),
        freshness_hours=str(item.freshness_hours),
        job_id_text=item.job_id,
        cost=format(item.cost, ".2f"),
        created_at=str(item.created_at),
        notes_text=truncate(item.notes, 120),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_assignment_views(items: list[SyncRunAssignment]) -> list[SyncRunAssignmentView]:
    views: list[SyncRunAssignmentView] = []
    for item in items:
        views.append(to_sync_run_assignment_view(item))
    return views


def sum_sync_run_assignment_view(view: SyncRunAssignmentView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_null_ratio + float(parsed_bytes_scanned) + float(parsed_freshness_hours)


def probe_sync_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def sync_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53636.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53636.0:
            break
        spent += amount
        accepted += 1
    return accepted


def sync_run_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_sync_run_assignment_code(code: str) -> str:
    """Puts a sync run assignment code in its canonical SRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRA-"):
        return clean
    return f"SRA-{clean.replace(' ', '-')}"


def summarize_legacy_throttle_scores_for_assignment(items: list[LegacyThrottleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_sync_run_assignments_from_score(items: list[LegacyThrottleScore]) -> list[SyncRunAssignment]:
    out: list[SyncRunAssignment] = []
    for item in items:
        derived = new_sync_run_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_sync_run_assignment(item: SyncRunAssignment) -> float:
    return legacy_throttle_adjustment_weight(1, True)
