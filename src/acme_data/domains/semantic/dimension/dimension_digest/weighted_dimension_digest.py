"""Weighted dimension digests: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedDimensionDigestStatus(StrEnum):
    """Where a weighted dimension digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedDimensionDigest:
    """A weighted dimension digest as the dimension team keeps it."""

    code: str
    title: str
    created_at: int
    retries: int
    job_id: str
    window_days: int
    drift: float
    partition: str
    status: WeightedDimensionDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDimensionDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedDimensionDigestStatus) -> bool:
        match self.status:
            case WeightedDimensionDigestStatus.PROPOSED:
                return next_ == WeightedDimensionDigestStatus.APPROVED
            case WeightedDimensionDigestStatus.APPROVED:
                match next_:
                    case WeightedDimensionDigestStatus.WITHDRAWN:
                        return True
                return False
            case WeightedDimensionDigestStatus.REJECTED:
                match next_:
                    case WeightedDimensionDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDimensionDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dimension digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted dimension digest'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.drift - float(self.retries), 2)

    def copy(self) -> WeightedDimensionDigest:
        return WeightedDimensionDigest(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            retries=self.retries,
            job_id=self.job_id,
            window_days=self.window_days,
            drift=self.drift,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_dimension_digest(code: str, title: str) -> WeightedDimensionDigest:
    """Starts a weighted dimension digest in status proposed."""
    return WeightedDimensionDigest(
        code=code,
        title=title,
        created_at=0,
        retries=0,
        job_id="",
        window_days=0,
        drift=0.0,
        partition="",
        status=WeightedDimensionDigestStatus.PROPOSED,
    )


class WeightedDimensionDigestStore(Protocol):
    """Keeps weighted dimension digests by code."""

    def find(self, code: str) -> WeightedDimensionDigest | None: ...

    def save(self, item: WeightedDimensionDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDimensionDigest]: ...


@dataclass
class MemoryWeightedDimensionDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDimensionDigest]
    order: list[str]

    def find(self, code: str) -> WeightedDimensionDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDimensionDigest) -> None:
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

    def list(self) -> list[WeightedDimensionDigest]:
        out: list[WeightedDimensionDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dimension_digest_store() -> WeightedDimensionDigestStore:
    return MemoryWeightedDimensionDigestStore(items={}, order=[])


@dataclass
class CachedWeightedDimensionDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDimensionDigestStore
    entries: dict[str, WeightedDimensionDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDimensionDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDimensionDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDimensionDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDimensionDigest]:
        return self.inner.list()


def new_cached_weighted_dimension_digest_store(
    inner: MemoryWeightedDimensionDigestStore,
    ttl: int,
    clock: Clock,
) -> WeightedDimensionDigestStore:
    return CachedWeightedDimensionDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDimensionDigestQuery:
    """Selects weighted dimension digests. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDimensionDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDimensionDigest]) -> list[WeightedDimensionDigest]:
        matched: list[WeightedDimensionDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dimension_digests(
    store: WeightedDimensionDigestStore,
    query: WeightedDimensionDigestQuery,
) -> list[WeightedDimensionDigest]:
    return query.apply(store.list())


class WeightedDimensionDigestModifier(Protocol):
    """One step of the weighted dimension digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDimensionDigest, value: float) -> float: ...


@dataclass
class CapWeightedDimensionDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDimensionDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedDimensionDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedDimensionDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedDimensionDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDimensionDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDimensionDigestEngine:
    """Runs the weighted dimension digest steps in order and keeps a trace of each."""

    steps: list[WeightedDimensionDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedDimensionDigest) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[WeightedDimensionDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_dimension_digest_engine(flags: Registry) -> WeightedDimensionDigestEngine:
    return WeightedDimensionDigestEngine(
        steps=[CapWeightedDimensionDigestAdjuster(cap=5695.0), PercentWeightedDimensionDigestAdjuster(percent=-23.2), FlaggedWeightedDimensionDigestAdjuster(flags=flags, flag="weighted-dimension-digest-lenient", percent=1.3)],
        trace=[],
        floor=1.5,
        ceiling=4394.3,
    )


@dataclass
class WeightedDimensionDigestView:
    """How screens and exports show a weighted dimension digest."""

    code_text: str
    title: str
    created_at_text: str
    retries: str
    job_id_text: str
    window_days: str
    drift: str
    partition: str
    status_label: str


def to_weighted_dimension_digest_view(item: WeightedDimensionDigest) -> WeightedDimensionDigestView:
    return WeightedDimensionDigestView(
        code_text=item.code,
        title=item.title,
        created_at_text=str(item.created_at),
        retries=str(item.retries),
        job_id_text=item.job_id,
        window_days=str(item.window_days),
        drift=format(item.drift, ".2f"),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_dimension_digest_views(items: list[WeightedDimensionDigest]) -> list[WeightedDimensionDigestView]:
    views: list[WeightedDimensionDigestView] = []
    for item in items:
        views.append(to_weighted_dimension_digest_view(item))
    return views


def sum_weighted_dimension_digest_view(view: WeightedDimensionDigestView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_retries = int(view.retries)
    parsed_window_days = int(view.window_days)
    return float(parsed_created_at) + float(parsed_retries) + float(parsed_window_days)


def probe_weighted_dimension_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-dimension-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_dimension_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77900.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77900.0:
            break
        spent += amount
        accepted += 1
    return accepted
