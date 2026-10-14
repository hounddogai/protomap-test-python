"""Default feature view snapshots: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DefaultFeatureViewSnapshotStatus(StrEnum):
    """Where a default feature view snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultFeatureViewSnapshot:
    """The record of a default feature view snapshot and its current status."""

    code: str
    label: str
    limit: int
    rate: float
    locale: str
    contact_email: str
    region: str
    batch_size: int
    active: bool
    status: DefaultFeatureViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewSnapshotStatus) -> bool:
        match self.status:
            case DefaultFeatureViewSnapshotStatus.CREATED:
                return next_ == DefaultFeatureViewSnapshotStatus.VALIDATED or next_ == DefaultFeatureViewSnapshotStatus.PUBLISHED
            case DefaultFeatureViewSnapshotStatus.VALIDATED:
                return next_ == DefaultFeatureViewSnapshotStatus.RETIRED
            case DefaultFeatureViewSnapshotStatus.PUBLISHED:
                return next_ == DefaultFeatureViewSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: DefaultFeatureViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.limit) * float(self.batch_size), 2)

    def copy(self) -> DefaultFeatureViewSnapshot:
        return DefaultFeatureViewSnapshot(
            code=self.code,
            label=self.label,
            limit=self.limit,
            rate=self.rate,
            locale=self.locale,
            contact_email=self.contact_email,
            region=self.region,
            batch_size=self.batch_size,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_feature_view_snapshot(code: str, label: str) -> DefaultFeatureViewSnapshot:
    """Starts a default feature view snapshot in status created."""
    return DefaultFeatureViewSnapshot(
        code=code,
        label=label,
        limit=0,
        rate=0.0,
        locale="",
        contact_email="",
        region="",
        batch_size=0,
        active=False,
        status=DefaultFeatureViewSnapshotStatus.CREATED,
    )


class DefaultFeatureViewSnapshotStore(Protocol):
    """Keeps default feature view snapshots by code."""

    def find(self, code: str) -> DefaultFeatureViewSnapshot | None: ...

    def save(self, item: DefaultFeatureViewSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultFeatureViewSnapshot]: ...


@dataclass
class MemoryDefaultFeatureViewSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultFeatureViewSnapshot]
    order: list[str]

    def find(self, code: str) -> DefaultFeatureViewSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultFeatureViewSnapshot) -> None:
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

    def list(self) -> list[DefaultFeatureViewSnapshot]:
        out: list[DefaultFeatureViewSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_feature_view_snapshot_store() -> DefaultFeatureViewSnapshotStore:
    return MemoryDefaultFeatureViewSnapshotStore(items={}, order=[])


@dataclass
class CachedDefaultFeatureViewSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultFeatureViewSnapshotStore
    entries: dict[str, DefaultFeatureViewSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultFeatureViewSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultFeatureViewSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultFeatureViewSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultFeatureViewSnapshot]:
        return self.inner.list()


def new_cached_default_feature_view_snapshot_store(
    inner: MemoryDefaultFeatureViewSnapshotStore,
    ttl: int,
    clock: Clock,
) -> DefaultFeatureViewSnapshotStore:
    return CachedDefaultFeatureViewSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultFeatureViewSnapshotQuery:
    """Selects default feature view snapshots. Empty fields match all."""

    locale: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultFeatureViewSnapshot) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultFeatureViewSnapshot]) -> list[DefaultFeatureViewSnapshot]:
        matched: list[DefaultFeatureViewSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_feature_view_snapshots(
    store: DefaultFeatureViewSnapshotStore,
    query: DefaultFeatureViewSnapshotQuery,
) -> list[DefaultFeatureViewSnapshot]:
    return query.apply(store.list())


class DefaultFeatureViewSnapshotModifier(Protocol):
    """One step of the default feature view snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultFeatureViewSnapshot, value: float) -> float: ...


@dataclass
class PercentDefaultFeatureViewSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultFeatureViewSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultFeatureViewSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultFeatureViewSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultFeatureViewSnapshotLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: DefaultFeatureViewSnapshot, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class DefaultFeatureViewSnapshotEngine:
    """Runs the default feature view snapshot steps in order and keeps a trace of each."""

    steps: list[DefaultFeatureViewSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultFeatureViewSnapshot) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[DefaultFeatureViewSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_feature_view_snapshot_engine() -> DefaultFeatureViewSnapshotEngine:
    return DefaultFeatureViewSnapshotEngine(
        steps=[PercentDefaultFeatureViewSnapshotAdjuster(percent=0.5), RoundingDefaultFeatureViewSnapshotAdjuster(step=1.0), DefaultFeatureViewSnapshotLimitOffsetAdjuster(weight=0.82)],
        trace=[],
        floor=4.1,
        ceiling=84847.7,
    )


def default_feature_view_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33328.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33328.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_feature_view_snapshot(score: float) -> str:
    """Names the band a default feature view snapshot score falls in."""
    if score < 8.3:
        return "low"
    if score < 19.4:
        return "watch"
    if score < 87.0:
        return "critical"
    return "medium"


def normalize_default_feature_view_snapshot_code(code: str) -> str:
    """Puts a default feature view snapshot code in its canonical DFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DFVS-"):
        return clean
    return f"DFVS-{clean.replace(' ', '-')}"


def default_feature_view_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
