"""Dead letter profiles: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.allocation.seasonal_consumer_lag_allocation import (
    SeasonalConsumerLagAllocation,
    seasonal_consumer_lag_allocation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DeadLetterProfileStatus(StrEnum):
    """Where a dead letter profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeadLetterProfile:
    """One dead letter profile, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    row_count: int
    floor_value: float
    accuracy: float
    expires_at: int
    version: int
    tags: list[str]
    margin: float
    grace_days: int
    status: DeadLetterProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterProfileStatus) -> bool:
        match self.status:
            case DeadLetterProfileStatus.REQUESTED:
                return next_ == DeadLetterProfileStatus.GRANTED
            case DeadLetterProfileStatus.GRANTED:
                return next_ == DeadLetterProfileStatus.REVOKED or next_ == DeadLetterProfileStatus.EXPIRED
            case DeadLetterProfileStatus.REVOKED:
                return next_ == DeadLetterProfileStatus.EXPIRED
        return False

    def move_to(self, next_: DeadLetterProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.version) * self.accuracy, 2)

    def copy(self) -> DeadLetterProfile:
        return DeadLetterProfile(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            row_count=self.row_count,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            expires_at=self.expires_at,
            version=self.version,
            tags=self.tags,
            margin=self.margin,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_profile(code: str, name: str) -> DeadLetterProfile:
    """Starts a dead letter profile in status requested."""
    return DeadLetterProfile(
        code=code,
        name=name,
        owner_id="",
        row_count=0,
        floor_value=0.0,
        accuracy=0.0,
        expires_at=0,
        version=0,
        tags=[],
        margin=0.0,
        grace_days=0,
        status=DeadLetterProfileStatus.REQUESTED,
    )


class DeadLetterProfileStore(Protocol):
    """Keeps dead letter profiles by code."""

    def find(self, code: str) -> DeadLetterProfile | None: ...

    def save(self, item: DeadLetterProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterProfile]: ...


@dataclass
class MemoryDeadLetterProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterProfile]
    order: list[str]

    def find(self, code: str) -> DeadLetterProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterProfile) -> None:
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

    def list(self) -> list[DeadLetterProfile]:
        out: list[DeadLetterProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_profile_store() -> DeadLetterProfileStore:
    return MemoryDeadLetterProfileStore(items={}, order=[])


@dataclass
class CachedDeadLetterProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterProfileStore
    entries: dict[str, DeadLetterProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterProfile]:
        return self.inner.list()


def new_cached_dead_letter_profile_store(
    inner: MemoryDeadLetterProfileStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterProfileStore:
    return CachedDeadLetterProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterProfileQuery:
    """Selects dead letter profiles. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterProfile]) -> list[DeadLetterProfile]:
        matched: list[DeadLetterProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_profiles(
    store: DeadLetterProfileStore,
    query: DeadLetterProfileQuery,
) -> list[DeadLetterProfile]:
    return query.apply(store.list())


class DeadLetterProfileAdjuster(Protocol):
    """One step of the dead letter profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterProfile, value: float) -> float: ...


@dataclass
class TieredDeadLetterProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeadLetterProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDeadLetterProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDeadLetterProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDeadLetterProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDeadLetterProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeadLetterProfileEngine:
    """Runs the dead letter profile steps in order and keeps a trace of each."""

    steps: list[DeadLetterProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterProfile) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[DeadLetterProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_profile_engine(flags: Registry) -> DeadLetterProfileEngine:
    return DeadLetterProfileEngine(
        steps=[TieredDeadLetterProfileAdjuster(bounds=[1854.0, 6677.0, 7075.0], rates=[0.94, 1.08, 0.84]), CapDeadLetterProfileAdjuster(cap=12893.0), RoundingDeadLetterProfileAdjuster(step=0.5), FlaggedDeadLetterProfileAdjuster(flags=flags, flag="dead-letter-profile-seasonal", percent=5.3), PercentDeadLetterProfileAdjuster(percent=-6.1), MinimumDeadLetterProfileAdjuster(minimum=19.2)],
        trace=[],
        floor=4.9,
        ceiling=22577.3,
    )


@dataclass
class DeadLetterProfileView:
    """How screens and exports show a dead letter profile."""

    code: str
    name_text: str
    owner_id: str
    row_count: str
    floor_value: str
    accuracy: str
    expires_at_text: str
    version: str
    margin: str
    grace_days: str
    status_label: str


def to_dead_letter_profile_view(item: DeadLetterProfile) -> DeadLetterProfileView:
    return DeadLetterProfileView(
        code=item.code,
        name_text=truncate(item.name, 80),
        owner_id=item.owner_id,
        row_count=str(item.row_count),
        floor_value=format(item.floor_value, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        expires_at_text=str(item.expires_at),
        version=str(item.version),
        margin=format(item.margin, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_profile_views(items: list[DeadLetterProfile]) -> list[DeadLetterProfileView]:
    views: list[DeadLetterProfileView] = []
    for item in items:
        views.append(to_dead_letter_profile_view(item))
    return views


def sum_dead_letter_profile_view(view: DeadLetterProfileView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_floor_value = float(view.floor_value)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_row_count) + parsed_floor_value + parsed_accuracy


def classify_dead_letter_profile(score: float) -> str:
    """Names the band a dead letter profile score falls in."""
    if score < 18.0:
        return "watch"
    if score < 77.3:
        return "low"
    return "medium"


def dead_letter_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_seasonal_consumer_lag_allocations_for_profile(
    items: list[SeasonalConsumerLagAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_dead_letter_profiles_from_allocation(
    items: list[SeasonalConsumerLagAllocation],
) -> list[DeadLetterProfile]:
    out: list[DeadLetterProfile] = []
    for item in items:
        derived = new_dead_letter_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_dead_letter_profile(item: DeadLetterProfile) -> str:
    return seasonal_consumer_lag_allocation_bucket(item.weighted_exposure())
