"""Pending snapshot profiles: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class PendingSnapshotProfileStatus(StrEnum):
    """Where a pending snapshot profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingSnapshotProfile:
    """A pending snapshot profile as the snapshot team keeps it."""

    code: str
    title: str
    minimum: float
    tags: list[str]
    segment: str
    window_days: int
    status: PendingSnapshotProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotProfileStatus) -> bool:
        match self.status:
            case PendingSnapshotProfileStatus.REQUESTED:
                match next_:
                    case PendingSnapshotProfileStatus.REVOKED:
                        return True
                return False
            case PendingSnapshotProfileStatus.GRANTED:
                match next_:
                    case PendingSnapshotProfileStatus.REVOKED | PendingSnapshotProfileStatus.EXPIRED:
                        return True
                return False
            case PendingSnapshotProfileStatus.REVOKED:
                return next_ == PendingSnapshotProfileStatus.EXPIRED
        return False

    def move_to(self, next_: PendingSnapshotProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.window_days) - self.minimum, 2)

    def copy(self) -> PendingSnapshotProfile:
        return PendingSnapshotProfile(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            tags=self.tags,
            segment=self.segment,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_snapshot_profile(code: str, title: str) -> PendingSnapshotProfile:
    """Starts a pending snapshot profile in status requested."""
    return PendingSnapshotProfile(
        code=code,
        title=title,
        minimum=0.0,
        tags=[],
        segment="",
        window_days=0,
        status=PendingSnapshotProfileStatus.REQUESTED,
    )


class PendingSnapshotProfileStore(Protocol):
    """Keeps pending snapshot profiles by code."""

    def find(self, code: str) -> PendingSnapshotProfile | None: ...

    def save(self, item: PendingSnapshotProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSnapshotProfile]: ...


@dataclass
class MemoryPendingSnapshotProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSnapshotProfile]
    order: list[str]

    def find(self, code: str) -> PendingSnapshotProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSnapshotProfile) -> None:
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

    def list(self) -> list[PendingSnapshotProfile]:
        out: list[PendingSnapshotProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_snapshot_profile_store() -> PendingSnapshotProfileStore:
    return MemoryPendingSnapshotProfileStore(items={}, order=[])


@dataclass
class CachedPendingSnapshotProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSnapshotProfileStore
    entries: dict[str, PendingSnapshotProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSnapshotProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSnapshotProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSnapshotProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSnapshotProfile]:
        return self.inner.list()


def new_cached_pending_snapshot_profile_store(
    inner: MemoryPendingSnapshotProfileStore,
    ttl: int,
    clock: Clock,
) -> PendingSnapshotProfileStore:
    return CachedPendingSnapshotProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSnapshotProfileQuery:
    """Selects pending snapshot profiles. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSnapshotProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSnapshotProfile]) -> list[PendingSnapshotProfile]:
        matched: list[PendingSnapshotProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_snapshot_profiles(
    store: PendingSnapshotProfileStore,
    query: PendingSnapshotProfileQuery,
) -> list[PendingSnapshotProfile]:
    return query.apply(store.list())


class PendingSnapshotProfileModifier(Protocol):
    """One step of the pending snapshot profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSnapshotProfile, value: float) -> float: ...


@dataclass
class CapPendingSnapshotProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingSnapshotProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentPendingSnapshotProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PendingSnapshotProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingSnapshotProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingSnapshotProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingSnapshotProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingSnapshotProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingSnapshotProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingSnapshotProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingSnapshotProfileEngine:
    """Runs the pending snapshot profile steps in order and keeps a trace of each."""

    steps: list[PendingSnapshotProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingSnapshotProfile) -> float:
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

    def evaluate_all(self, items: list[PendingSnapshotProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_snapshot_profile_engine(flags: Registry) -> PendingSnapshotProfileEngine:
    return PendingSnapshotProfileEngine(
        steps=[CapPendingSnapshotProfileAdjuster(cap=33405.0), SegmentPendingSnapshotProfileAdjuster(factors={"central": 1.15}), PercentPendingSnapshotProfileAdjuster(percent=16.0), MinimumPendingSnapshotProfileAdjuster(minimum=39.8), FlaggedPendingSnapshotProfileAdjuster(flags=flags, flag="pending-snapshot-profile-global", percent=1.9)],
        trace=[],
        floor=1.5,
        ceiling=32526.4,
    )


def classify_pending_snapshot_profile(score: float) -> str:
    """Names the band a pending snapshot profile score falls in."""
    if score < 26.3:
        return "minimal"
    if score < 48.8:
        return "ok"
    if score < 51.0:
        return "low"
    return "critical"


def pending_snapshot_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_pending_snapshot_profile_code(code: str) -> str:
    """Puts a pending snapshot profile code in its canonical PSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSP-"):
        return clean
    return f"PSP-{clean.replace(' ', '-')}"
