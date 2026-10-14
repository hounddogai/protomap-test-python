"""Rolling profile segments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingProfileSegmentStatus(StrEnum):
    """Where a rolling profile segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingProfileSegment:
    """The record of a rolling profile segment and its current status."""

    code: str
    name: str
    limit: int
    drift: float
    version: int
    owner_team: str
    accuracy: float
    approved: bool
    weight: float
    batch_size: int
    status: RollingProfileSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingProfileSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingProfileSegmentStatus) -> bool:
        match self.status:
            case RollingProfileSegmentStatus.DRAFT:
                match next_:
                    case RollingProfileSegmentStatus.PENDING | RollingProfileSegmentStatus.CLOSED:
                        return True
                return False
            case RollingProfileSegmentStatus.PENDING:
                match next_:
                    case RollingProfileSegmentStatus.ACTIVE:
                        return True
                return False
            case RollingProfileSegmentStatus.ACTIVE:
                match next_:
                    case RollingProfileSegmentStatus.SUSPENDED | RollingProfileSegmentStatus.CLOSED:
                        return True
                return False
            case RollingProfileSegmentStatus.SUSPENDED:
                return next_ == RollingProfileSegmentStatus.CLOSED
        return False

    def move_to(self, next_: RollingProfileSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling profile segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'rolling profile segment'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.version) - self.weight, 2)

    def copy(self) -> RollingProfileSegment:
        return RollingProfileSegment(
            code=self.code,
            name=self.name,
            limit=self.limit,
            drift=self.drift,
            version=self.version,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            approved=self.approved,
            weight=self.weight,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_profile_segment(code: str, name: str) -> RollingProfileSegment:
    """Starts a rolling profile segment in status draft."""
    return RollingProfileSegment(
        code=code,
        name=name,
        limit=0,
        drift=0.0,
        version=0,
        owner_team="",
        accuracy=0.0,
        approved=False,
        weight=0.0,
        batch_size=0,
        status=RollingProfileSegmentStatus.DRAFT,
    )


class RollingProfileSegmentStore(Protocol):
    """Keeps rolling profile segments by code."""

    def find(self, code: str) -> RollingProfileSegment | None: ...

    def save(self, item: RollingProfileSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingProfileSegment]: ...


@dataclass
class MemoryRollingProfileSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingProfileSegment]
    order: list[str]

    def find(self, code: str) -> RollingProfileSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingProfileSegment) -> None:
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

    def list(self) -> list[RollingProfileSegment]:
        out: list[RollingProfileSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_profile_segment_store() -> RollingProfileSegmentStore:
    return MemoryRollingProfileSegmentStore(items={}, order=[])


@dataclass
class CachedRollingProfileSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingProfileSegmentStore
    entries: dict[str, RollingProfileSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingProfileSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingProfileSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingProfileSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingProfileSegment]:
        return self.inner.list()


def new_cached_rolling_profile_segment_store(
    inner: MemoryRollingProfileSegmentStore,
    ttl: int,
    clock: Clock,
) -> RollingProfileSegmentStore:
    return CachedRollingProfileSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingProfileSegmentQuery:
    """Selects rolling profile segments. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingProfileSegment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingProfileSegment]) -> list[RollingProfileSegment]:
        matched: list[RollingProfileSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_profile_segments(
    store: RollingProfileSegmentStore,
    query: RollingProfileSegmentQuery,
) -> list[RollingProfileSegment]:
    return query.apply(store.list())


class RollingProfileSegmentFactor(Protocol):
    """One step of the rolling profile segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingProfileSegment, value: float) -> float: ...


@dataclass
class TieredRollingProfileSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingProfileSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingProfileSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingProfileSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingProfileSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingProfileSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingProfileSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingProfileSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingProfileSegmentEngine:
    """Runs the rolling profile segment steps in order and keeps a trace of each."""

    steps: list[RollingProfileSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingProfileSegment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RollingProfileSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_profile_segment_engine(flags: Registry) -> RollingProfileSegmentEngine:
    return RollingProfileSegmentEngine(
        steps=[TieredRollingProfileSegmentAdjuster(bounds=[225.0, 3281.0, 7178.0], rates=[1.07, 1.04, 0.98]), FlaggedRollingProfileSegmentAdjuster(flags=flags, flag="rolling-profile-segment-seasonal", percent=-1.6), MinimumRollingProfileSegmentAdjuster(minimum=44.8), RoundingRollingProfileSegmentAdjuster(step=0.05)],
        trace=[],
        floor=0.3,
        ceiling=28024.5,
    )


@dataclass
class RollingProfileSegmentView:
    """How screens and exports show a rolling profile segment."""

    code: str
    name: str
    limit_text: str
    drift: str
    version: str
    owner_team: str
    accuracy: str
    approved: str
    weight: str
    batch_size: str
    status_label: str


def to_rolling_profile_segment_view(item: RollingProfileSegment) -> RollingProfileSegmentView:
    return RollingProfileSegmentView(
        code=item.code,
        name=item.name,
        limit_text=str(item.limit),
        drift=format(item.drift, ".2f"),
        version=str(item.version),
        owner_team=item.owner_team,
        accuracy=format(item.accuracy, ".2f"),
        approved=f"{item.approved}",
        weight=format(item.weight, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_profile_segment_views(items: list[RollingProfileSegment]) -> list[RollingProfileSegmentView]:
    views: list[RollingProfileSegmentView] = []
    for item in items:
        views.append(to_rolling_profile_segment_view(item))
    return views


def sum_rolling_profile_segment_view(view: RollingProfileSegmentView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_drift = float(view.drift)
    parsed_version = int(view.version)
    return float(parsed_limit) + parsed_drift + float(parsed_version)


def rolling_profile_segment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def rolling_profile_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_profile_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-profile-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_profile_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
