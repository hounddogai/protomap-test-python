"""Scheduled exposure snapshots: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.lenient_exposure_tier.batched_exposure_draft import (
    BatchedExposureDraft,
)
from acme_data.domains.experimentation.exposure.lenient_exposure_tier.exposure_review import (
    classify_exposure_review,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledExposureSnapshotStatus(StrEnum):
    """Where a scheduled exposure snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledExposureSnapshot:
    """A scheduled exposure snapshot as the exposure team keeps it."""

    code: str
    name: str
    duration_minutes: int
    reviewer: str
    job_id: str
    margin: float
    status: ScheduledExposureSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExposureSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExposureSnapshotStatus) -> bool:
        match self.status:
            case ScheduledExposureSnapshotStatus.PLANNED:
                match next_:
                    case ScheduledExposureSnapshotStatus.CANCELLED:
                        return True
                return False
            case ScheduledExposureSnapshotStatus.SCHEDULED:
                return next_ == ScheduledExposureSnapshotStatus.IN_PROGRESS or next_ == ScheduledExposureSnapshotStatus.COMPLETED
            case ScheduledExposureSnapshotStatus.IN_PROGRESS:
                match next_:
                    case ScheduledExposureSnapshotStatus.COMPLETED:
                        return True
                return False
            case ScheduledExposureSnapshotStatus.COMPLETED:
                return next_ == ScheduledExposureSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledExposureSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled exposure snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) - self.margin, 2)

    def copy(self) -> ScheduledExposureSnapshot:
        return ScheduledExposureSnapshot(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            reviewer=self.reviewer,
            job_id=self.job_id,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_exposure_snapshot(code: str, name: str) -> ScheduledExposureSnapshot:
    """Starts a scheduled exposure snapshot in status planned."""
    return ScheduledExposureSnapshot(
        code=code,
        name=name,
        duration_minutes=0,
        reviewer="",
        job_id="",
        margin=0.0,
        status=ScheduledExposureSnapshotStatus.PLANNED,
    )


class ScheduledExposureSnapshotRule(Protocol):
    """A rule a scheduled exposure snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExposureSnapshot) -> list[str]: ...


@dataclass
class ScheduledExposureSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExposureSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExposureSnapshotRequiredReviewerRule:
    message: str

    def check(self, item: ScheduledExposureSnapshot) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExposureSnapshotNameLengthRule:
    max_length: int

    def check(self, item: ScheduledExposureSnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExposureSnapshotValidator:
    """Runs every rule of a scheduled exposure snapshot."""

    rules: list[ScheduledExposureSnapshotRule]

    def validate(self, item: ScheduledExposureSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExposureSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExposureSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_exposure_snapshot_validator() -> ScheduledExposureSnapshotValidator:
    return ScheduledExposureSnapshotValidator(
        rules=[ScheduledExposureSnapshotCodePrefixRule(prefix="Q"), ScheduledExposureSnapshotRequiredReviewerRule(message="scheduled exposure snapshot needs a value"), ScheduledExposureSnapshotNameLengthRule(max_length=80)],
    )


class ScheduledExposureSnapshotStore(Protocol):
    """Keeps scheduled exposure snapshots by code."""

    def find(self, code: str) -> ScheduledExposureSnapshot | None: ...

    def save(self, item: ScheduledExposureSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExposureSnapshot]: ...


@dataclass
class MemoryScheduledExposureSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExposureSnapshot]
    order: list[str]

    def find(self, code: str) -> ScheduledExposureSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExposureSnapshot) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ScheduledExposureSnapshot]:
        out: list[ScheduledExposureSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_exposure_snapshot_store() -> ScheduledExposureSnapshotStore:
    return MemoryScheduledExposureSnapshotStore(items={}, order=[])


@dataclass
class CachedScheduledExposureSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExposureSnapshotStore
    entries: dict[str, ScheduledExposureSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExposureSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExposureSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExposureSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExposureSnapshot]:
        return self.inner.list()


def new_cached_scheduled_exposure_snapshot_store(
    inner: MemoryScheduledExposureSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExposureSnapshotStore:
    return CachedScheduledExposureSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExposureSnapshotQuery:
    """Selects scheduled exposure snapshots. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExposureSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExposureSnapshot]) -> list[ScheduledExposureSnapshot]:
        matched: list[ScheduledExposureSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_exposure_snapshots(
    store: ScheduledExposureSnapshotStore,
    query: ScheduledExposureSnapshotQuery,
) -> list[ScheduledExposureSnapshot]:
    return query.apply(store.list())


@dataclass
class ScheduledExposureSnapshotView:
    """How screens and exports show a scheduled exposure snapshot."""

    code: str
    name: str
    duration_minutes_text: str
    reviewer: str
    job_id: str
    margin: str
    status_label: str


def to_scheduled_exposure_snapshot_view(item: ScheduledExposureSnapshot) -> ScheduledExposureSnapshotView:
    return ScheduledExposureSnapshotView(
        code=item.code,
        name=item.name,
        duration_minutes_text=str(item.duration_minutes),
        reviewer=item.reviewer,
        job_id=item.job_id,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_exposure_snapshot_views(
    items: list[ScheduledExposureSnapshot],
) -> list[ScheduledExposureSnapshotView]:
    views: list[ScheduledExposureSnapshotView] = []
    for item in items:
        views.append(to_scheduled_exposure_snapshot_view(item))
    return views


def sum_scheduled_exposure_snapshot_view(view: ScheduledExposureSnapshotView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_margin = float(view.margin)
    return float(parsed_duration_minutes) + parsed_margin


@dataclass
class ScheduledExposureSnapshotReport:
    """Totals of scheduled exposure snapshots by name."""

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


def build_scheduled_exposure_snapshot_report(
    title: str,
    items: list[ScheduledExposureSnapshot],
    clock: Clock,
) -> ScheduledExposureSnapshotReport:
    groups: dict[str, list[ScheduledExposureSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledExposureSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ScheduledExposureSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_exposure_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-exposure-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_exposure_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_exposure_drafts_for_snapshot(items: list[BatchedExposureDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_scheduled_exposure_snapshots_from_draft(
    items: list[BatchedExposureDraft],
) -> list[ScheduledExposureSnapshot]:
    out: list[ScheduledExposureSnapshot] = []
    for item in items:
        derived = new_scheduled_exposure_snapshot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_scheduled_exposure_snapshot(item: ScheduledExposureSnapshot) -> str:
    return classify_exposure_review(item.adjusted_total())
