"""Manual replay overrides: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ManualReplayOverrideStatus(StrEnum):
    """Where a manual replay override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualReplayOverride:
    """A manual replay override. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    discount: float
    score: float
    approved: bool
    phone: str
    expires_at: int
    summary: str
    limit: int
    cost: float
    status: ManualReplayOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayOverrideStatus) -> bool:
        match self.status:
            case ManualReplayOverrideStatus.REQUESTED:
                return next_ == ManualReplayOverrideStatus.GRANTED or next_ == ManualReplayOverrideStatus.EXPIRED
            case ManualReplayOverrideStatus.GRANTED:
                return next_ == ManualReplayOverrideStatus.REVOKED or next_ == ManualReplayOverrideStatus.EXPIRED
            case ManualReplayOverrideStatus.REVOKED:
                match next_:
                    case ManualReplayOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualReplayOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(self.cost * self.discount, 2)

    def copy(self) -> ManualReplayOverride:
        return ManualReplayOverride(
            code=self.code,
            title=self.title,
            drift=self.drift,
            discount=self.discount,
            score=self.score,
            approved=self.approved,
            phone=self.phone,
            expires_at=self.expires_at,
            summary=self.summary,
            limit=self.limit,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_replay_override(code: str, title: str) -> ManualReplayOverride:
    """Starts a manual replay override in status requested."""
    return ManualReplayOverride(
        code=code,
        title=title,
        drift=0.0,
        discount=0.0,
        score=0.0,
        approved=False,
        phone="",
        expires_at=0,
        summary="",
        limit=0,
        cost=0.0,
        status=ManualReplayOverrideStatus.REQUESTED,
    )


class ManualReplayOverrideStore(Protocol):
    """Keeps manual replay overrides by code."""

    def find(self, code: str) -> ManualReplayOverride | None: ...

    def save(self, item: ManualReplayOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayOverride]: ...


@dataclass
class MemoryManualReplayOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayOverride]
    order: list[str]

    def find(self, code: str) -> ManualReplayOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayOverride) -> None:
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

    def list(self) -> list[ManualReplayOverride]:
        out: list[ManualReplayOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_override_store() -> ManualReplayOverrideStore:
    return MemoryManualReplayOverrideStore(items={}, order=[])


@dataclass
class CachedManualReplayOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayOverrideStore
    entries: dict[str, ManualReplayOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayOverride]:
        return self.inner.list()


def new_cached_manual_replay_override_store(
    inner: MemoryManualReplayOverrideStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayOverrideStore:
    return CachedManualReplayOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualReplayOverrideQuery:
    """Selects manual replay overrides. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayOverride]) -> list[ManualReplayOverride]:
        matched: list[ManualReplayOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_overrides(
    store: ManualReplayOverrideStore,
    query: ManualReplayOverrideQuery,
) -> list[ManualReplayOverride]:
    return query.apply(store.list())


class ManualReplayOverrideFactor(Protocol):
    """One step of the manual replay override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualReplayOverride, value: float) -> float: ...


@dataclass
class TieredManualReplayOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualReplayOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleManualReplayOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualReplayOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualReplayOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualReplayOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualReplayOverrideEngine:
    """Runs the manual replay override steps in order and keeps a trace of each."""

    steps: list[ManualReplayOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualReplayOverride) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualReplayOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_replay_override_engine() -> ManualReplayOverrideEngine:
    return ManualReplayOverrideEngine(
        steps=[TieredManualReplayOverrideAdjuster(bounds=[2118.0, 2436.0], rates=[1.03, 0.86]), TitleManualReplayOverrideAdjuster(factors={"south": 0.72, "online": 0.91}), PercentManualReplayOverrideAdjuster(percent=-24.9)],
        trace=[],
        floor=1.7,
        ceiling=23445.7,
    )


def classify_manual_replay_override(score: float) -> str:
    """Names the band a manual replay override score falls in."""
    if score < 8.2:
        return "critical"
    if score < 25.2:
        return "minimal"
    if score < 26.0:
        return "high"
    if score < 64.7:
        return "watch"
    return "elevated"


def manual_replay_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_replay_override_code(code: str) -> str:
    """Puts a manual replay override code in its canonical MRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRO-"):
        return clean
    return f"MRO-{clean.replace(' ', '-')}"
