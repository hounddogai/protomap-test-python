"""Rollback snapshots: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackSnapshotStatus(StrEnum):
    """Where a rollback snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollbackSnapshot:
    """A rollback snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    dataset_id: str
    active: bool
    label: str
    feature_name: str
    segment: str
    rate: float
    status: RollbackSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackSnapshotStatus) -> bool:
        match self.status:
            case RollbackSnapshotStatus.REQUESTED:
                match next_:
                    case RollbackSnapshotStatus.REVOKED | RollbackSnapshotStatus.EXPIRED:
                        return True
                return False
            case RollbackSnapshotStatus.GRANTED:
                match next_:
                    case RollbackSnapshotStatus.REVOKED:
                        return True
                return False
            case RollbackSnapshotStatus.REVOKED:
                match next_:
                    case RollbackSnapshotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> RollbackSnapshot:
        return RollbackSnapshot(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            active=self.active,
            label=self.label,
            feature_name=self.feature_name,
            segment=self.segment,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rollback_snapshot(code: str, title: str) -> RollbackSnapshot:
    """Starts a rollback snapshot in status requested."""
    return RollbackSnapshot(
        code=code,
        title=title,
        dataset_id="",
        active=False,
        label="",
        feature_name="",
        segment="",
        rate=0.0,
        status=RollbackSnapshotStatus.REQUESTED,
    )


class RollbackSnapshotRule(Protocol):
    """A rule a rollback snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RollbackSnapshot) -> list[str]: ...


@dataclass
class RollbackSnapshotRequiredTitleRule:
    message: str

    def check(self, item: RollbackSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: RollbackSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackSnapshotRequiredLabelRule:
    message: str

    def check(self, item: RollbackSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackSnapshotAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: RollbackSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is not allowed"]
        return []


@dataclass
class RollbackSnapshotValidator:
    """Runs every rule of a rollback snapshot."""

    rules: list[RollbackSnapshotRule]

    def validate(self, item: RollbackSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_snapshot_validator() -> RollbackSnapshotValidator:
    return RollbackSnapshotValidator(
        rules=[RollbackSnapshotRequiredTitleRule(message="rollback snapshot needs a value"), RollbackSnapshotTitleLengthRule(max_length=16), RollbackSnapshotRequiredLabelRule(message="rollback snapshot needs this field"), RollbackSnapshotAllowedDatasetIdRule(allowed=["capped", "rolling"])],
    )


class RollbackSnapshotStore(Protocol):
    """Keeps rollback snapshots by code."""

    def find(self, code: str) -> RollbackSnapshot | None: ...

    def save(self, item: RollbackSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackSnapshot]: ...


@dataclass
class MemoryRollbackSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackSnapshot]
    order: list[str]

    def find(self, code: str) -> RollbackSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackSnapshot) -> None:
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

    def list(self) -> list[RollbackSnapshot]:
        out: list[RollbackSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_snapshot_store() -> RollbackSnapshotStore:
    return MemoryRollbackSnapshotStore(items={}, order=[])


@dataclass
class CachedRollbackSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackSnapshotStore
    entries: dict[str, RollbackSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackSnapshot]:
        return self.inner.list()


def new_cached_rollback_snapshot_store(
    inner: MemoryRollbackSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RollbackSnapshotStore:
    return CachedRollbackSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackSnapshotQuery:
    """Selects rollback snapshots. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackSnapshot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackSnapshot]) -> list[RollbackSnapshot]:
        matched: list[RollbackSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_snapshots(store: RollbackSnapshotStore, query: RollbackSnapshotQuery) -> list[RollbackSnapshot]:
    return query.apply(store.list())


@dataclass
class RollbackSnapshotView:
    """How screens and exports show a rollback snapshot."""

    code: str
    title_text: str
    dataset_id_text: str
    active_text: str
    label: str
    feature_name_text: str
    segment_text: str
    rate_text: str
    status_label: str


def to_rollback_snapshot_view(item: RollbackSnapshot) -> RollbackSnapshotView:
    return RollbackSnapshotView(
        code=item.code,
        title_text=item.title,
        dataset_id_text=truncate(item.dataset_id, 120),
        active_text=f"{item.active}",
        label=truncate(item.label, 80),
        feature_name_text=item.feature_name,
        segment_text=item.segment,
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_snapshot_views(items: list[RollbackSnapshot]) -> list[RollbackSnapshotView]:
    views: list[RollbackSnapshotView] = []
    for item in items:
        views.append(to_rollback_snapshot_view(item))
    return views


def sum_rollback_snapshot_view(view: RollbackSnapshotView) -> float:
    parsed_rate = float(view.rate_text)
    return parsed_rate


@dataclass
class RollbackSnapshotReport:
    """Totals of rollback snapshots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_rollback_snapshot_report(
    title: str,
    items: list[RollbackSnapshot],
    clock: Clock,
) -> RollbackSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollbackSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rollback_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
