"""Adaptive backfill manifests: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveBackfillManifestStatus(StrEnum):
    """Where a adaptive backfill manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveBackfillManifest:
    """One adaptive backfill manifest, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    phone: str
    row_count: int
    contact_email: str
    threshold: float
    archived: bool
    drift: float
    visible: bool
    status: AdaptiveBackfillManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBackfillManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBackfillManifestStatus) -> bool:
        match self.status:
            case AdaptiveBackfillManifestStatus.REQUESTED:
                return next_ == AdaptiveBackfillManifestStatus.GRANTED
            case AdaptiveBackfillManifestStatus.GRANTED:
                return next_ == AdaptiveBackfillManifestStatus.REVOKED
            case AdaptiveBackfillManifestStatus.REVOKED:
                return next_ == AdaptiveBackfillManifestStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveBackfillManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive backfill manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(self.drift + self.ceiling, 2)

    def copy(self) -> AdaptiveBackfillManifest:
        return AdaptiveBackfillManifest(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            phone=self.phone,
            row_count=self.row_count,
            contact_email=self.contact_email,
            threshold=self.threshold,
            archived=self.archived,
            drift=self.drift,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_backfill_manifest(code: str, name: str) -> AdaptiveBackfillManifest:
    """Starts a adaptive backfill manifest in status requested."""
    return AdaptiveBackfillManifest(
        code=code,
        name=name,
        ceiling=0.0,
        phone="",
        row_count=0,
        contact_email="",
        threshold=0.0,
        archived=False,
        drift=0.0,
        visible=False,
        status=AdaptiveBackfillManifestStatus.REQUESTED,
    )


class AdaptiveBackfillManifestStore(Protocol):
    """Keeps adaptive backfill manifests by code."""

    def find(self, code: str) -> AdaptiveBackfillManifest | None: ...

    def save(self, item: AdaptiveBackfillManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveBackfillManifest]: ...


@dataclass
class MemoryAdaptiveBackfillManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveBackfillManifest]
    order: list[str]

    def find(self, code: str) -> AdaptiveBackfillManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveBackfillManifest) -> None:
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

    def list(self) -> list[AdaptiveBackfillManifest]:
        out: list[AdaptiveBackfillManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_backfill_manifest_store() -> AdaptiveBackfillManifestStore:
    return MemoryAdaptiveBackfillManifestStore(items={}, order=[])


@dataclass
class CachedAdaptiveBackfillManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveBackfillManifestStore
    entries: dict[str, AdaptiveBackfillManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveBackfillManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveBackfillManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveBackfillManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveBackfillManifest]:
        return self.inner.list()


def new_cached_adaptive_backfill_manifest_store(
    inner: MemoryAdaptiveBackfillManifestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveBackfillManifestStore:
    return CachedAdaptiveBackfillManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveBackfillManifestQuery:
    """Selects adaptive backfill manifests. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveBackfillManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveBackfillManifest]) -> list[AdaptiveBackfillManifest]:
        matched: list[AdaptiveBackfillManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_backfill_manifests(
    store: AdaptiveBackfillManifestStore,
    query: AdaptiveBackfillManifestQuery,
) -> list[AdaptiveBackfillManifest]:
    return query.apply(store.list())


class AdaptiveBackfillManifestAdjuster(Protocol):
    """One step of the adaptive backfill manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveBackfillManifest, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveBackfillManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveBackfillManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameAdaptiveBackfillManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveBackfillManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveBackfillManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveBackfillManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveBackfillManifestRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: AdaptiveBackfillManifest, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CapAdaptiveBackfillManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveBackfillManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveBackfillManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveBackfillManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveBackfillManifestEngine:
    """Runs the adaptive backfill manifest steps in order and keeps a trace of each."""

    steps: list[AdaptiveBackfillManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveBackfillManifest) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveBackfillManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_backfill_manifest_engine(flags: Registry) -> AdaptiveBackfillManifestEngine:
    return AdaptiveBackfillManifestEngine(
        steps=[FlaggedAdaptiveBackfillManifestAdjuster(flags=flags, flag="adaptive-backfill-manifest-capped", percent=0.1), NameAdaptiveBackfillManifestAdjuster(factors={"retail": 0.97, "west": 1.06, "south": 1.18}), RoundingAdaptiveBackfillManifestAdjuster(step=5.0), AdaptiveBackfillManifestRowCountOffsetAdjuster(weight=0.13), CapAdaptiveBackfillManifestAdjuster(cap=38496.0), PercentAdaptiveBackfillManifestAdjuster(percent=-5.3)],
        trace=[],
        floor=0.9,
        ceiling=3207.4,
    )


def adaptive_backfill_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78460.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78460.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_backfill_manifest(score: float) -> str:
    """Names the band a adaptive backfill manifest score falls in."""
    if score < 5.3:
        return "minimal"
    if score < 18.7:
        return "medium"
    return "critical"


def adaptive_backfill_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def adaptive_backfill_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
