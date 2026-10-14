"""Batched deployment estimates: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedDeploymentEstimateStatus(StrEnum):
    """Where a batched deployment estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedDeploymentEstimate:
    """One batched deployment estimate, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    column: str
    null_ratio: float
    weight: float
    country: str
    visible: bool
    ends_at: int
    status: BatchedDeploymentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDeploymentEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedDeploymentEstimateStatus) -> bool:
        match self.status:
            case BatchedDeploymentEstimateStatus.PLANNED:
                return next_ == BatchedDeploymentEstimateStatus.IN_PROGRESS or next_ == BatchedDeploymentEstimateStatus.COMPLETED
            case BatchedDeploymentEstimateStatus.SCHEDULED:
                return next_ == BatchedDeploymentEstimateStatus.CANCELLED
            case BatchedDeploymentEstimateStatus.IN_PROGRESS:
                match next_:
                    case BatchedDeploymentEstimateStatus.COMPLETED | BatchedDeploymentEstimateStatus.CANCELLED:
                        return True
                return False
            case BatchedDeploymentEstimateStatus.COMPLETED:
                return next_ == BatchedDeploymentEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedDeploymentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched deployment estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'batched deployment estimate'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.ends_at) + self.weight, 2)

    def copy(self) -> BatchedDeploymentEstimate:
        return BatchedDeploymentEstimate(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            column=self.column,
            null_ratio=self.null_ratio,
            weight=self.weight,
            country=self.country,
            visible=self.visible,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_deployment_estimate(code: str, title: str) -> BatchedDeploymentEstimate:
    """Starts a batched deployment estimate in status planned."""
    return BatchedDeploymentEstimate(
        code=code,
        title=title,
        watermark=0,
        column="",
        null_ratio=0.0,
        weight=0.0,
        country="",
        visible=False,
        ends_at=0,
        status=BatchedDeploymentEstimateStatus.PLANNED,
    )


class BatchedDeploymentEstimateStore(Protocol):
    """Keeps batched deployment estimates by code."""

    def find(self, code: str) -> BatchedDeploymentEstimate | None: ...

    def save(self, item: BatchedDeploymentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDeploymentEstimate]: ...


@dataclass
class MemoryBatchedDeploymentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDeploymentEstimate]
    order: list[str]

    def find(self, code: str) -> BatchedDeploymentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDeploymentEstimate) -> None:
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

    def list(self) -> list[BatchedDeploymentEstimate]:
        out: list[BatchedDeploymentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_deployment_estimate_store() -> BatchedDeploymentEstimateStore:
    return MemoryBatchedDeploymentEstimateStore(items={}, order=[])


@dataclass
class CachedBatchedDeploymentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDeploymentEstimateStore
    entries: dict[str, BatchedDeploymentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDeploymentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDeploymentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDeploymentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDeploymentEstimate]:
        return self.inner.list()


def new_cached_batched_deployment_estimate_store(
    inner: MemoryBatchedDeploymentEstimateStore,
    ttl: int,
    clock: Clock,
) -> BatchedDeploymentEstimateStore:
    return CachedBatchedDeploymentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDeploymentEstimateQuery:
    """Selects batched deployment estimates. Empty fields match all."""

    country: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDeploymentEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDeploymentEstimate]) -> list[BatchedDeploymentEstimate]:
        matched: list[BatchedDeploymentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_deployment_estimates(
    store: BatchedDeploymentEstimateStore,
    query: BatchedDeploymentEstimateQuery,
) -> list[BatchedDeploymentEstimate]:
    return query.apply(store.list())


class BatchedDeploymentEstimateFactor(Protocol):
    """One step of the batched deployment estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDeploymentEstimate, value: float) -> float: ...


@dataclass
class MinimumBatchedDeploymentEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedDeploymentEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedDeploymentEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedDeploymentEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedDeploymentEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDeploymentEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedDeploymentEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDeploymentEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedDeploymentEstimateEngine:
    """Runs the batched deployment estimate steps in order and keeps a trace of each."""

    steps: list[BatchedDeploymentEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedDeploymentEstimate) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[BatchedDeploymentEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_deployment_estimate_engine() -> BatchedDeploymentEstimateEngine:
    return BatchedDeploymentEstimateEngine(
        steps=[MinimumBatchedDeploymentEstimateAdjuster(minimum=19.9), CapBatchedDeploymentEstimateAdjuster(cap=17460.0), PercentBatchedDeploymentEstimateAdjuster(percent=-22.5), TieredBatchedDeploymentEstimateAdjuster(bounds=[4970.0, 7531.0, 8381.0, 9069.0], rates=[1.05, 1.1, 1.1, 1.11])],
        trace=[],
        floor=3.9,
        ceiling=63637.4,
    )


def batched_deployment_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_batched_deployment_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-deployment-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_deployment_estimate_code(code: str) -> str:
    """Puts a batched deployment estimate code in its canonical BDE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BDE-"):
        return clean
    return f"BDE-{clean.replace(' ', '-')}"
