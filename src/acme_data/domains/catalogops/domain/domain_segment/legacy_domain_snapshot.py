"""Legacy domain snapshots: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LegacyDomainSnapshotStatus(StrEnum):
    """Where a legacy domain snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyDomainSnapshot:
    """A legacy domain snapshot as the domain team keeps it."""

    code: str
    name: str
    pinned: bool
    dataset_id: str
    feature_name: str
    priority: int
    attempts: int
    status: LegacyDomainSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDomainSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyDomainSnapshotStatus) -> bool:
        match self.status:
            case LegacyDomainSnapshotStatus.PLANNED:
                return next_ == LegacyDomainSnapshotStatus.IN_PROGRESS or next_ == LegacyDomainSnapshotStatus.CANCELLED
            case LegacyDomainSnapshotStatus.SCHEDULED:
                match next_:
                    case LegacyDomainSnapshotStatus.IN_PROGRESS | LegacyDomainSnapshotStatus.CANCELLED:
                        return True
                return False
            case LegacyDomainSnapshotStatus.IN_PROGRESS:
                match next_:
                    case LegacyDomainSnapshotStatus.CANCELLED:
                        return True
                return False
            case LegacyDomainSnapshotStatus.COMPLETED:
                return next_ == LegacyDomainSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyDomainSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy domain snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(float(self.attempts) + float(self.priority), 2)

    def copy(self) -> LegacyDomainSnapshot:
        return LegacyDomainSnapshot(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            priority=self.priority,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_domain_snapshot(code: str, name: str) -> LegacyDomainSnapshot:
    """Starts a legacy domain snapshot in status planned."""
    return LegacyDomainSnapshot(
        code=code,
        name=name,
        pinned=False,
        dataset_id="",
        feature_name="",
        priority=0,
        attempts=0,
        status=LegacyDomainSnapshotStatus.PLANNED,
    )


class LegacyDomainSnapshotStore(Protocol):
    """Keeps legacy domain snapshots by code."""

    def find(self, code: str) -> LegacyDomainSnapshot | None: ...

    def save(self, item: LegacyDomainSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDomainSnapshot]: ...


@dataclass
class MemoryLegacyDomainSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDomainSnapshot]
    order: list[str]

    def find(self, code: str) -> LegacyDomainSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDomainSnapshot) -> None:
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

    def list(self) -> list[LegacyDomainSnapshot]:
        out: list[LegacyDomainSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_domain_snapshot_store() -> LegacyDomainSnapshotStore:
    return MemoryLegacyDomainSnapshotStore(items={}, order=[])


@dataclass
class CachedLegacyDomainSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDomainSnapshotStore
    entries: dict[str, LegacyDomainSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDomainSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDomainSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDomainSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDomainSnapshot]:
        return self.inner.list()


def new_cached_legacy_domain_snapshot_store(
    inner: MemoryLegacyDomainSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LegacyDomainSnapshotStore:
    return CachedLegacyDomainSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDomainSnapshotQuery:
    """Selects legacy domain snapshots. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDomainSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDomainSnapshot]) -> list[LegacyDomainSnapshot]:
        matched: list[LegacyDomainSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_domain_snapshots(
    store: LegacyDomainSnapshotStore,
    query: LegacyDomainSnapshotQuery,
) -> list[LegacyDomainSnapshot]:
    return query.apply(store.list())


class LegacyDomainSnapshotModifier(Protocol):
    """One step of the legacy domain snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDomainSnapshot, value: float) -> float: ...


@dataclass
class MinimumLegacyDomainSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDomainSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyDomainSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDomainSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyDomainSnapshotPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: LegacyDomainSnapshot, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentLegacyDomainSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyDomainSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyDomainSnapshotEngine:
    """Runs the legacy domain snapshot steps in order and keeps a trace of each."""

    steps: list[LegacyDomainSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyDomainSnapshot) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[LegacyDomainSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_domain_snapshot_engine(flags: Registry) -> LegacyDomainSnapshotEngine:
    return LegacyDomainSnapshotEngine(
        steps=[MinimumLegacyDomainSnapshotAdjuster(minimum=31.6), FlaggedLegacyDomainSnapshotAdjuster(flags=flags, flag="legacy-domain-snapshot-tiered", percent=5.8), LegacyDomainSnapshotPriorityOffsetAdjuster(weight=0.79), PercentLegacyDomainSnapshotAdjuster(percent=13.7)],
        trace=[],
        floor=2.9,
        ceiling=77872.3,
    )


@dataclass
class LegacyDomainSnapshotView:
    """How screens and exports show a legacy domain snapshot."""

    code_text: str
    name: str
    pinned: str
    dataset_id: str
    feature_name: str
    priority_text: str
    attempts: str
    status_label: str


def to_legacy_domain_snapshot_view(item: LegacyDomainSnapshot) -> LegacyDomainSnapshotView:
    return LegacyDomainSnapshotView(
        code_text=truncate(item.code, 80),
        name=truncate(item.name, 120),
        pinned=f"{item.pinned}",
        dataset_id=item.dataset_id,
        feature_name=truncate(item.feature_name, 64),
        priority_text=str(item.priority),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_domain_snapshot_views(items: list[LegacyDomainSnapshot]) -> list[LegacyDomainSnapshotView]:
    views: list[LegacyDomainSnapshotView] = []
    for item in items:
        views.append(to_legacy_domain_snapshot_view(item))
    return views


def sum_legacy_domain_snapshot_view(view: LegacyDomainSnapshotView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_priority) + float(parsed_attempts)


def legacy_domain_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71178.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71178.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_domain_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_domain_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_domain_snapshot(score: float) -> str:
    """Names the band a legacy domain snapshot score falls in."""
    if score < 42.8:
        return "watch"
    if score < 68.8:
        return "elevated"
    return "medium"
