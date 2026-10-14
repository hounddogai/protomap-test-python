"""Legacy shadow snapshots: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyShadowSnapshotStatus(StrEnum):
    """Where a legacy shadow snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyShadowSnapshot:
    """A legacy shadow snapshot as the shadow team keeps it."""

    code: str
    title: str
    grace_days: int
    job_id: str
    currency: str
    status: LegacyShadowSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyShadowSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyShadowSnapshotStatus) -> bool:
        match self.status:
            case LegacyShadowSnapshotStatus.REQUESTED:
                match next_:
                    case LegacyShadowSnapshotStatus.GRANTED:
                        return True
                return False
            case LegacyShadowSnapshotStatus.GRANTED:
                match next_:
                    case LegacyShadowSnapshotStatus.REVOKED:
                        return True
                return False
            case LegacyShadowSnapshotStatus.REVOKED:
                match next_:
                    case LegacyShadowSnapshotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyShadowSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy shadow snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> LegacyShadowSnapshot:
        return LegacyShadowSnapshot(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            job_id=self.job_id,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_shadow_snapshot(code: str, title: str) -> LegacyShadowSnapshot:
    """Starts a legacy shadow snapshot in status requested."""
    return LegacyShadowSnapshot(
        code=code,
        title=title,
        grace_days=0,
        job_id="",
        currency="",
        status=LegacyShadowSnapshotStatus.REQUESTED,
    )


class LegacyShadowSnapshotStore(Protocol):
    """Keeps legacy shadow snapshots by code."""

    def find(self, code: str) -> LegacyShadowSnapshot | None: ...

    def save(self, item: LegacyShadowSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyShadowSnapshot]: ...


@dataclass
class MemoryLegacyShadowSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyShadowSnapshot]
    order: list[str]

    def find(self, code: str) -> LegacyShadowSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyShadowSnapshot) -> None:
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

    def list(self) -> list[LegacyShadowSnapshot]:
        out: list[LegacyShadowSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_shadow_snapshot_store() -> LegacyShadowSnapshotStore:
    return MemoryLegacyShadowSnapshotStore(items={}, order=[])


@dataclass
class CachedLegacyShadowSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyShadowSnapshotStore
    entries: dict[str, LegacyShadowSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyShadowSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyShadowSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyShadowSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyShadowSnapshot]:
        return self.inner.list()


def new_cached_legacy_shadow_snapshot_store(
    inner: MemoryLegacyShadowSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LegacyShadowSnapshotStore:
    return CachedLegacyShadowSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyShadowSnapshotQuery:
    """Selects legacy shadow snapshots. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyShadowSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyShadowSnapshot]) -> list[LegacyShadowSnapshot]:
        matched: list[LegacyShadowSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_shadow_snapshots(
    store: LegacyShadowSnapshotStore,
    query: LegacyShadowSnapshotQuery,
) -> list[LegacyShadowSnapshot]:
    return query.apply(store.list())


class LegacyShadowSnapshotFactor(Protocol):
    """One step of the legacy shadow snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyShadowSnapshot, value: float) -> float: ...


@dataclass
class LegacyShadowSnapshotGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: LegacyShadowSnapshot, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TitleLegacyShadowSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyShadowSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyShadowSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyShadowSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyShadowSnapshotEngine:
    """Runs the legacy shadow snapshot steps in order and keeps a trace of each."""

    steps: list[LegacyShadowSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyShadowSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyShadowSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_shadow_snapshot_engine() -> LegacyShadowSnapshotEngine:
    return LegacyShadowSnapshotEngine(
        steps=[LegacyShadowSnapshotGraceDaysOffsetAdjuster(weight=0.18), TitleLegacyShadowSnapshotAdjuster(factors={"online": 1.26}), RoundingLegacyShadowSnapshotAdjuster(step=0.1)],
        trace=[],
        floor=0.5,
        ceiling=3129.9,
    )


def probe_legacy_shadow_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-shadow-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_shadow_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78258.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78258.0:
            break
        spent += amount
        accepted += 1
    return accepted
