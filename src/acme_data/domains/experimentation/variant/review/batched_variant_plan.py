"""Batched variant plans: the record, its stores, calculation, and policies."""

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


class BatchedVariantPlanStatus(StrEnum):
    """Where a batched variant plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedVariantPlan:
    """A batched variant plan as the variant team keeps it."""

    code: str
    title: str
    amount: float
    discount: float
    label: str
    expires_at: int
    status: BatchedVariantPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedVariantPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedVariantPlanStatus) -> bool:
        match self.status:
            case BatchedVariantPlanStatus.OPEN:
                return next_ == BatchedVariantPlanStatus.REOPENED or next_ == BatchedVariantPlanStatus.ARCHIVED
            case BatchedVariantPlanStatus.IN_REVIEW:
                match next_:
                    case BatchedVariantPlanStatus.REOPENED:
                        return True
                return False
            case BatchedVariantPlanStatus.RESOLVED:
                match next_:
                    case BatchedVariantPlanStatus.REOPENED:
                        return True
                return False
            case BatchedVariantPlanStatus.REOPENED:
                match next_:
                    case BatchedVariantPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedVariantPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched variant plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(self.amount - self.discount, 2)

    def copy(self) -> BatchedVariantPlan:
        return BatchedVariantPlan(
            code=self.code,
            title=self.title,
            amount=self.amount,
            discount=self.discount,
            label=self.label,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_variant_plan(code: str, title: str) -> BatchedVariantPlan:
    """Starts a batched variant plan in status open."""
    return BatchedVariantPlan(
        code=code,
        title=title,
        amount=0.0,
        discount=0.0,
        label="",
        expires_at=0,
        status=BatchedVariantPlanStatus.OPEN,
    )


class BatchedVariantPlanStore(Protocol):
    """Keeps batched variant plans by code."""

    def find(self, code: str) -> BatchedVariantPlan | None: ...

    def save(self, item: BatchedVariantPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedVariantPlan]: ...


@dataclass
class MemoryBatchedVariantPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedVariantPlan]
    order: list[str]

    def find(self, code: str) -> BatchedVariantPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedVariantPlan) -> None:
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

    def list(self) -> list[BatchedVariantPlan]:
        out: list[BatchedVariantPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_variant_plan_store() -> BatchedVariantPlanStore:
    return MemoryBatchedVariantPlanStore(items={}, order=[])


@dataclass
class CachedBatchedVariantPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedVariantPlanStore
    entries: dict[str, BatchedVariantPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedVariantPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedVariantPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedVariantPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedVariantPlan]:
        return self.inner.list()


def new_cached_batched_variant_plan_store(
    inner: MemoryBatchedVariantPlanStore,
    ttl: int,
    clock: Clock,
) -> BatchedVariantPlanStore:
    return CachedBatchedVariantPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedVariantPlanQuery:
    """Selects batched variant plans. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedVariantPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedVariantPlan]) -> list[BatchedVariantPlan]:
        matched: list[BatchedVariantPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_variant_plans(
    store: BatchedVariantPlanStore,
    query: BatchedVariantPlanQuery,
) -> list[BatchedVariantPlan]:
    return query.apply(store.list())


class BatchedVariantPlanModifier(Protocol):
    """One step of the batched variant plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedVariantPlan, value: float) -> float: ...


@dataclass
class MinimumBatchedVariantPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedVariantPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleBatchedVariantPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedVariantPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedVariantPlanExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: BatchedVariantPlan, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class BatchedVariantPlanEngine:
    """Runs the batched variant plan steps in order and keeps a trace of each."""

    steps: list[BatchedVariantPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedVariantPlan) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[BatchedVariantPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_variant_plan_engine() -> BatchedVariantPlanEngine:
    return BatchedVariantPlanEngine(
        steps=[MinimumBatchedVariantPlanAdjuster(minimum=15.0), TitleBatchedVariantPlanAdjuster(factors={"west": 1.27}), BatchedVariantPlanExpiresAtOffsetAdjuster(weight=1.1)],
        trace=[],
        floor=3.4,
        ceiling=53959.0,
    )


def batched_variant_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_batched_variant_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-variant-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_variant_plan(score: float) -> str:
    """Names the band a batched variant plan score falls in."""
    if score < 39.8:
        return "watch"
    if score < 84.6:
        return "elevated"
    return "critical"


def normalize_batched_variant_plan_code(code: str) -> str:
    """Puts a batched variant plan code in its canonical BVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BVP-"):
        return clean
    return f"BVP-{clean.replace(' ', '-')}"
