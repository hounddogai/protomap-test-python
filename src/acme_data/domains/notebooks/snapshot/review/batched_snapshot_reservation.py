"""Batched snapshot reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedSnapshotReservationStatus(StrEnum):
    """Where a batched snapshot reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedSnapshotReservation:
    """A batched snapshot reservation. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    expires_at: int
    region: str
    active: bool
    owner_team: str
    partition: str
    locale: str
    duration_minutes: int
    archived: bool
    status: BatchedSnapshotReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSnapshotReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedSnapshotReservationStatus) -> bool:
        match self.status:
            case BatchedSnapshotReservationStatus.OPEN:
                match next_:
                    case BatchedSnapshotReservationStatus.IN_REVIEW | BatchedSnapshotReservationStatus.REOPENED:
                        return True
                return False
            case BatchedSnapshotReservationStatus.IN_REVIEW:
                return next_ == BatchedSnapshotReservationStatus.RESOLVED
            case BatchedSnapshotReservationStatus.RESOLVED:
                return next_ == BatchedSnapshotReservationStatus.REOPENED
            case BatchedSnapshotReservationStatus.REOPENED:
                match next_:
                    case BatchedSnapshotReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedSnapshotReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched snapshot reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched snapshot reservation'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.expires_at), 2)

    def copy(self) -> BatchedSnapshotReservation:
        return BatchedSnapshotReservation(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            expires_at=self.expires_at,
            region=self.region,
            active=self.active,
            owner_team=self.owner_team,
            partition=self.partition,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_snapshot_reservation(code: str, label: str) -> BatchedSnapshotReservation:
    """Starts a batched snapshot reservation in status open."""
    return BatchedSnapshotReservation(
        code=code,
        label=label,
        checksum="",
        expires_at=0,
        region="",
        active=False,
        owner_team="",
        partition="",
        locale="",
        duration_minutes=0,
        archived=False,
        status=BatchedSnapshotReservationStatus.OPEN,
    )


class BatchedSnapshotReservationRule(Protocol):
    """A rule a batched snapshot reservation must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSnapshotReservation) -> list[str]: ...


@dataclass
class BatchedSnapshotReservationCodePrefixRule:
    prefix: str

    def check(self, item: BatchedSnapshotReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedSnapshotReservationRequiredCodeRule:
    message: str

    def check(self, item: BatchedSnapshotReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSnapshotReservationRequiredChecksumRule:
    message: str

    def check(self, item: BatchedSnapshotReservation) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSnapshotReservationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedSnapshotReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class BatchedSnapshotReservationLabelLengthRule:
    max_length: int

    def check(self, item: BatchedSnapshotReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSnapshotReservationRequiredLabelRule:
    message: str

    def check(self, item: BatchedSnapshotReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSnapshotReservationValidator:
    """Runs every rule of a batched snapshot reservation."""

    rules: list[BatchedSnapshotReservationRule]

    def validate(self, item: BatchedSnapshotReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedSnapshotReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSnapshotReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_snapshot_reservation_validator() -> BatchedSnapshotReservationValidator:
    return BatchedSnapshotReservationValidator(
        rules=[BatchedSnapshotReservationCodePrefixRule(prefix="Q"), BatchedSnapshotReservationRequiredCodeRule(message="batched snapshot reservation needs a value"), BatchedSnapshotReservationRequiredChecksumRule(message="batched snapshot reservation needs an entry"), BatchedSnapshotReservationAllowedLabelRule(allowed=["primary"]), BatchedSnapshotReservationLabelLengthRule(max_length=255), BatchedSnapshotReservationRequiredLabelRule(message="batched snapshot reservation needs this field")],
    )


class BatchedSnapshotReservationModifier(Protocol):
    """One step of the batched snapshot reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedSnapshotReservation, value: float) -> float: ...


@dataclass
class CapBatchedSnapshotReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedSnapshotReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumBatchedSnapshotReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedSnapshotReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedSnapshotReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedSnapshotReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBatchedSnapshotReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedSnapshotReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedSnapshotReservationEngine:
    """Runs the batched snapshot reservation steps in order and keeps a trace of each."""

    steps: list[BatchedSnapshotReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedSnapshotReservation) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[BatchedSnapshotReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_snapshot_reservation_engine(flags: Registry) -> BatchedSnapshotReservationEngine:
    return BatchedSnapshotReservationEngine(
        steps=[CapBatchedSnapshotReservationAdjuster(cap=12745.0), MinimumBatchedSnapshotReservationAdjuster(minimum=30.7), TieredBatchedSnapshotReservationAdjuster(bounds=[1186.0, 1742.0], rates=[1.09, 1.15]), FlaggedBatchedSnapshotReservationAdjuster(flags=flags, flag="batched-snapshot-reservation-pending", percent=9.5)],
        trace=[],
        floor=1.3,
        ceiling=73127.2,
    )


@dataclass
class BatchedSnapshotReservationView:
    """How screens and exports show a batched snapshot reservation."""

    code: str
    label: str
    checksum: str
    expires_at: str
    region_text: str
    active: str
    owner_team: str
    partition: str
    locale_text: str
    duration_minutes: str
    archived_text: str
    status_label: str


def to_batched_snapshot_reservation_view(item: BatchedSnapshotReservation) -> BatchedSnapshotReservationView:
    return BatchedSnapshotReservationView(
        code=item.code,
        label=item.label,
        checksum=item.checksum,
        expires_at=str(item.expires_at),
        region_text=truncate(item.region, 40),
        active=f"{item.active}",
        owner_team=truncate(item.owner_team, 80),
        partition=item.partition,
        locale_text=item.locale,
        duration_minutes=str(item.duration_minutes),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_snapshot_reservation_views(
    items: list[BatchedSnapshotReservation],
) -> list[BatchedSnapshotReservationView]:
    views: list[BatchedSnapshotReservationView] = []
    for item in items:
        views.append(to_batched_snapshot_reservation_view(item))
    return views


def sum_batched_snapshot_reservation_view(view: BatchedSnapshotReservationView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_expires_at) + float(parsed_duration_minutes)


def batched_snapshot_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_batched_snapshot_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-snapshot-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_snapshot_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
