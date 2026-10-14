"""Seasonal join path requests: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalJoinPathRequestStatus(StrEnum):
    """Where a seasonal join path request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalJoinPathRequest:
    """A seasonal join path request as the join path team keeps it."""

    code: str
    name: str
    partition: str
    external_ref: str
    visible: bool
    capacity: int
    created_at: int
    updated_at: int
    attempts: int
    status: SeasonalJoinPathRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalJoinPathRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalJoinPathRequestStatus) -> bool:
        match self.status:
            case SeasonalJoinPathRequestStatus.NEW:
                return next_ == SeasonalJoinPathRequestStatus.FAILED
            case SeasonalJoinPathRequestStatus.QUEUED:
                return next_ == SeasonalJoinPathRequestStatus.DONE
            case SeasonalJoinPathRequestStatus.RUNNING:
                match next_:
                    case SeasonalJoinPathRequestStatus.DONE | SeasonalJoinPathRequestStatus.FAILED:
                        return True
                return False
            case SeasonalJoinPathRequestStatus.DONE:
                match next_:
                    case SeasonalJoinPathRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalJoinPathRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal join path request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(float(self.created_at) * float(self.capacity), 2)

    def copy(self) -> SeasonalJoinPathRequest:
        return SeasonalJoinPathRequest(
            code=self.code,
            name=self.name,
            partition=self.partition,
            external_ref=self.external_ref,
            visible=self.visible,
            capacity=self.capacity,
            created_at=self.created_at,
            updated_at=self.updated_at,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_join_path_request(code: str, name: str) -> SeasonalJoinPathRequest:
    """Starts a seasonal join path request in status new."""
    return SeasonalJoinPathRequest(
        code=code,
        name=name,
        partition="",
        external_ref="",
        visible=False,
        capacity=0,
        created_at=0,
        updated_at=0,
        attempts=0,
        status=SeasonalJoinPathRequestStatus.NEW,
    )


class SeasonalJoinPathRequestStore(Protocol):
    """Keeps seasonal join path requests by code."""

    def find(self, code: str) -> SeasonalJoinPathRequest | None: ...

    def save(self, item: SeasonalJoinPathRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalJoinPathRequest]: ...


@dataclass
class MemorySeasonalJoinPathRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalJoinPathRequest]
    order: list[str]

    def find(self, code: str) -> SeasonalJoinPathRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalJoinPathRequest) -> None:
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

    def list(self) -> list[SeasonalJoinPathRequest]:
        out: list[SeasonalJoinPathRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_join_path_request_store() -> SeasonalJoinPathRequestStore:
    return MemorySeasonalJoinPathRequestStore(items={}, order=[])


@dataclass
class CachedSeasonalJoinPathRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalJoinPathRequestStore
    entries: dict[str, SeasonalJoinPathRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalJoinPathRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalJoinPathRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalJoinPathRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalJoinPathRequest]:
        return self.inner.list()


def new_cached_seasonal_join_path_request_store(
    inner: MemorySeasonalJoinPathRequestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalJoinPathRequestStore:
    return CachedSeasonalJoinPathRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalJoinPathRequestQuery:
    """Selects seasonal join path requests. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalJoinPathRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalJoinPathRequest]) -> list[SeasonalJoinPathRequest]:
        matched: list[SeasonalJoinPathRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_join_path_requests(
    store: SeasonalJoinPathRequestStore,
    query: SeasonalJoinPathRequestQuery,
) -> list[SeasonalJoinPathRequest]:
    return query.apply(store.list())


class SeasonalJoinPathRequestModifier(Protocol):
    """One step of the seasonal join path request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalJoinPathRequest, value: float) -> float: ...


@dataclass
class TieredSeasonalJoinPathRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalJoinPathRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalJoinPathRequestAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: SeasonalJoinPathRequest, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumSeasonalJoinPathRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalJoinPathRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameSeasonalJoinPathRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalJoinPathRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalJoinPathRequestEngine:
    """Runs the seasonal join path request steps in order and keeps a trace of each."""

    steps: list[SeasonalJoinPathRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalJoinPathRequest) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[SeasonalJoinPathRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_join_path_request_engine() -> SeasonalJoinPathRequestEngine:
    return SeasonalJoinPathRequestEngine(
        steps=[TieredSeasonalJoinPathRequestAdjuster(bounds=[1644.0, 3607.0, 7338.0, 9820.0], rates=[0.97, 1.07, 0.82, 1.13]), SeasonalJoinPathRequestAttemptsOffsetAdjuster(weight=0.35), MinimumSeasonalJoinPathRequestAdjuster(minimum=3.1), NameSeasonalJoinPathRequestAdjuster(factors={"central": 0.97})],
        trace=[],
        floor=5.0,
        ceiling=86231.3,
    )


def probe_seasonal_join_path_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-join-path-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_join_path_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
