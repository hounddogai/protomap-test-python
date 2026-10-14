"""Storage tier snapshots: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.summary.chargeback_notice import classify_chargeback_notice
from acme_data.domains.costops.chargeback.summary.chargeback_plan import ChargebackPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierSnapshotStatus(StrEnum):
    """Where a storage tier snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StorageTierSnapshot:
    """The record of a storage tier snapshot and its current status."""

    code: str
    label: str
    expires_at: int
    version: int
    contact_email: str
    active: bool
    limit: int
    status: StorageTierSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StorageTierSnapshotStatus) -> bool:
        match self.status:
            case StorageTierSnapshotStatus.PROPOSED:
                return next_ == StorageTierSnapshotStatus.REJECTED
            case StorageTierSnapshotStatus.APPROVED:
                return next_ == StorageTierSnapshotStatus.WITHDRAWN
            case StorageTierSnapshotStatus.REJECTED:
                return next_ == StorageTierSnapshotStatus.WITHDRAWN
        return False

    def move_to(self, next_: StorageTierSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.limit) - float(self.expires_at), 2)

    def copy(self) -> StorageTierSnapshot:
        return StorageTierSnapshot(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            version=self.version,
            contact_email=self.contact_email,
            active=self.active,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_snapshot(code: str, label: str) -> StorageTierSnapshot:
    """Starts a storage tier snapshot in status proposed."""
    return StorageTierSnapshot(
        code=code,
        label=label,
        expires_at=0,
        version=0,
        contact_email="",
        active=False,
        limit=0,
        status=StorageTierSnapshotStatus.PROPOSED,
    )


class StorageTierSnapshotRule(Protocol):
    """A rule a storage tier snapshot must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierSnapshot) -> list[str]: ...


@dataclass
class StorageTierSnapshotRequiredContactEmailRule:
    message: str

    def check(self, item: StorageTierSnapshot) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierSnapshotContactEmailLengthRule:
    max_length: int

    def check(self, item: StorageTierSnapshot) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierSnapshotActiveGuardRule:
    limit: int

    def check(self, item: StorageTierSnapshot) -> list[str]:
        if item.active and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while active"]
        return []


@dataclass
class StorageTierSnapshotRequiredCodeRule:
    message: str

    def check(self, item: StorageTierSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierSnapshotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierSnapshot) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class StorageTierSnapshotValidator:
    """Runs every rule of a storage tier snapshot."""

    rules: list[StorageTierSnapshotRule]

    def validate(self, item: StorageTierSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_snapshot_validator() -> StorageTierSnapshotValidator:
    return StorageTierSnapshotValidator(
        rules=[StorageTierSnapshotRequiredContactEmailRule(message="storage tier snapshot needs a value"), StorageTierSnapshotContactEmailLengthRule(max_length=64), StorageTierSnapshotActiveGuardRule(limit=32), StorageTierSnapshotRequiredCodeRule(message="storage tier snapshot needs a value"), StorageTierSnapshotExpiresAtRangeRule(min=86400, max=86400)],
    )


class StorageTierSnapshotModifier(Protocol):
    """One step of the storage tier snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierSnapshot, value: float) -> float: ...


@dataclass
class CapStorageTierSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStorageTierSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStorageTierSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierSnapshotEngine:
    """Runs the storage tier snapshot steps in order and keeps a trace of each."""

    steps: list[StorageTierSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StorageTierSnapshot) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[StorageTierSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_storage_tier_snapshot_engine(flags: Registry) -> StorageTierSnapshotEngine:
    return StorageTierSnapshotEngine(
        steps=[CapStorageTierSnapshotAdjuster(cap=36018.0), FlaggedStorageTierSnapshotAdjuster(flags=flags, flag="storage-tier-snapshot-seasonal", percent=-7.4), PercentStorageTierSnapshotAdjuster(percent=4.0), TieredStorageTierSnapshotAdjuster(bounds=[347.0, 4530.0, 5955.0, 6322.0], rates=[0.89, 0.87, 1.09, 0.9])],
        trace=[],
        floor=0.1,
        ceiling=2390.8,
    )


@dataclass
class StorageTierSnapshotView:
    """How screens and exports show a storage tier snapshot."""

    code: str
    label_text: str
    expires_at: str
    version: str
    contact_email: str
    active: str
    limit_text: str
    status_label: str


def to_storage_tier_snapshot_view(item: StorageTierSnapshot) -> StorageTierSnapshotView:
    return StorageTierSnapshotView(
        code=item.code,
        label_text=truncate(item.label, 120),
        expires_at=str(item.expires_at),
        version=str(item.version),
        contact_email=item.contact_email,
        active=f"{item.active}",
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_snapshot_views(items: list[StorageTierSnapshot]) -> list[StorageTierSnapshotView]:
    views: list[StorageTierSnapshotView] = []
    for item in items:
        views.append(to_storage_tier_snapshot_view(item))
    return views


def sum_storage_tier_snapshot_view(view: StorageTierSnapshotView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_version = int(view.version)
    parsed_limit = int(view.limit_text)
    return float(parsed_expires_at) + float(parsed_version) + float(parsed_limit)


@dataclass
class StorageTierSnapshotReport:
    """Totals of storage tier snapshots by label."""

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


def build_storage_tier_snapshot_report(
    title: str,
    items: list[StorageTierSnapshot],
    clock: Clock,
) -> StorageTierSnapshotReport:
    groups: dict[str, list[StorageTierSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return StorageTierSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_storage_tier_snapshot_code(code: str) -> str:
    """Puts a storage tier snapshot code in its canonical STS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STS-"):
        return clean
    return f"STS-{clean.replace(' ', '-')}"


def classify_storage_tier_snapshot(score: float) -> str:
    """Names the band a storage tier snapshot score falls in."""
    if score < 13.1:
        return "elevated"
    if score < 16.0:
        return "low"
    if score < 77.2:
        return "watch"
    if score < 88.1:
        return "ok"
    return "minimal"


def summarize_chargeback_plans_for_snapshot(items: list[ChargebackPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_storage_tier_snapshots_from_plan(items: list[ChargebackPlan]) -> list[StorageTierSnapshot]:
    out: list[StorageTierSnapshot] = []
    for item in items:
        derived = new_storage_tier_snapshot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_storage_tier_snapshot_extra(item: StorageTierSnapshot) -> str:
    return classify_chargeback_notice(item.adjusted_volume())
