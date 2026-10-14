"""Default feature view tiers: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultFeatureViewTierStatus(StrEnum):
    """Where a default feature view tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultFeatureViewTier:
    """The record of a default feature view tier and its current status."""

    code: str
    label: str
    country: str
    summary: str
    contact_email: str
    timezone: str
    priority: int
    external_ref: str
    starts_at: int
    feature_name: str
    status: DefaultFeatureViewTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewTierStatus) -> bool:
        match self.status:
            case DefaultFeatureViewTierStatus.PROPOSED:
                return next_ == DefaultFeatureViewTierStatus.REJECTED
            case DefaultFeatureViewTierStatus.APPROVED:
                match next_:
                    case DefaultFeatureViewTierStatus.REJECTED | DefaultFeatureViewTierStatus.WITHDRAWN:
                        return True
                return False
            case DefaultFeatureViewTierStatus.REJECTED:
                return next_ == DefaultFeatureViewTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultFeatureViewTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default feature view tier'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) + float(self.priority), 2)

    def copy(self) -> DefaultFeatureViewTier:
        return DefaultFeatureViewTier(
            code=self.code,
            label=self.label,
            country=self.country,
            summary=self.summary,
            contact_email=self.contact_email,
            timezone=self.timezone,
            priority=self.priority,
            external_ref=self.external_ref,
            starts_at=self.starts_at,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_feature_view_tier(code: str, label: str) -> DefaultFeatureViewTier:
    """Starts a default feature view tier in status proposed."""
    return DefaultFeatureViewTier(
        code=code,
        label=label,
        country="",
        summary="",
        contact_email="",
        timezone="",
        priority=0,
        external_ref="",
        starts_at=0,
        feature_name="",
        status=DefaultFeatureViewTierStatus.PROPOSED,
    )


class DefaultFeatureViewTierStore(Protocol):
    """Keeps default feature view tiers by code."""

    def find(self, code: str) -> DefaultFeatureViewTier | None: ...

    def save(self, item: DefaultFeatureViewTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultFeatureViewTier]: ...


@dataclass
class MemoryDefaultFeatureViewTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultFeatureViewTier]
    order: list[str]

    def find(self, code: str) -> DefaultFeatureViewTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultFeatureViewTier) -> None:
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

    def list(self) -> list[DefaultFeatureViewTier]:
        out: list[DefaultFeatureViewTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_feature_view_tier_store() -> DefaultFeatureViewTierStore:
    return MemoryDefaultFeatureViewTierStore(items={}, order=[])


@dataclass
class CachedDefaultFeatureViewTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultFeatureViewTierStore
    entries: dict[str, DefaultFeatureViewTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultFeatureViewTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultFeatureViewTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultFeatureViewTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultFeatureViewTier]:
        return self.inner.list()


def new_cached_default_feature_view_tier_store(
    inner: MemoryDefaultFeatureViewTierStore,
    ttl: int,
    clock: Clock,
) -> DefaultFeatureViewTierStore:
    return CachedDefaultFeatureViewTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultFeatureViewTierQuery:
    """Selects default feature view tiers. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultFeatureViewTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultFeatureViewTier]) -> list[DefaultFeatureViewTier]:
        matched: list[DefaultFeatureViewTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_feature_view_tiers(
    store: DefaultFeatureViewTierStore,
    query: DefaultFeatureViewTierQuery,
) -> list[DefaultFeatureViewTier]:
    return query.apply(store.list())


class DefaultFeatureViewTierModifier(Protocol):
    """One step of the default feature view tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultFeatureViewTier, value: float) -> float: ...


@dataclass
class CapDefaultFeatureViewTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultFeatureViewTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryDefaultFeatureViewTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DefaultFeatureViewTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultFeatureViewTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultFeatureViewTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultFeatureViewTierPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: DefaultFeatureViewTier, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class DefaultFeatureViewTierEngine:
    """Runs the default feature view tier steps in order and keeps a trace of each."""

    steps: list[DefaultFeatureViewTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultFeatureViewTier) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[DefaultFeatureViewTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_feature_view_tier_engine() -> DefaultFeatureViewTierEngine:
    return DefaultFeatureViewTierEngine(
        steps=[CapDefaultFeatureViewTierAdjuster(cap=28939.0), CountryDefaultFeatureViewTierAdjuster(factors={"north": 1.09, "central": 1.22, "east": 1.23}), MinimumDefaultFeatureViewTierAdjuster(minimum=48.2), DefaultFeatureViewTierPriorityOffsetAdjuster(weight=1.61)],
        trace=[],
        floor=4.0,
        ceiling=23182.4,
    )


def normalize_default_feature_view_tier_code(code: str) -> str:
    """Puts a default feature view tier code in its canonical DFVT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DFVT-"):
        return clean
    return f"DFVT-{clean.replace(' ', '-')}"


def probe_default_feature_view_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-feature-view-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
