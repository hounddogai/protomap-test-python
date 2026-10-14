"""Legacy idle cluster audits: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyIdleClusterAuditStatus(StrEnum):
    """Where a legacy idle cluster audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyIdleClusterAudit:
    """The record of a legacy idle cluster audit and its current status."""

    code: str
    label: str
    amount: float
    partition: str
    cost: float
    owner_id: str
    active: bool
    status: LegacyIdleClusterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterAuditStatus) -> bool:
        match self.status:
            case LegacyIdleClusterAuditStatus.PLANNED:
                return next_ == LegacyIdleClusterAuditStatus.SCHEDULED
            case LegacyIdleClusterAuditStatus.SCHEDULED:
                return next_ == LegacyIdleClusterAuditStatus.CANCELLED
            case LegacyIdleClusterAuditStatus.IN_PROGRESS:
                return next_ == LegacyIdleClusterAuditStatus.COMPLETED
            case LegacyIdleClusterAuditStatus.COMPLETED:
                return next_ == LegacyIdleClusterAuditStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyIdleClusterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy idle cluster audit'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.amount - self.cost, 2)

    def copy(self) -> LegacyIdleClusterAudit:
        return LegacyIdleClusterAudit(
            code=self.code,
            label=self.label,
            amount=self.amount,
            partition=self.partition,
            cost=self.cost,
            owner_id=self.owner_id,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_idle_cluster_audit(code: str, label: str) -> LegacyIdleClusterAudit:
    """Starts a legacy idle cluster audit in status planned."""
    return LegacyIdleClusterAudit(
        code=code,
        label=label,
        amount=0.0,
        partition="",
        cost=0.0,
        owner_id="",
        active=False,
        status=LegacyIdleClusterAuditStatus.PLANNED,
    )


class LegacyIdleClusterAuditStore(Protocol):
    """Keeps legacy idle cluster audits by code."""

    def find(self, code: str) -> LegacyIdleClusterAudit | None: ...

    def save(self, item: LegacyIdleClusterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIdleClusterAudit]: ...


@dataclass
class MemoryLegacyIdleClusterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIdleClusterAudit]
    order: list[str]

    def find(self, code: str) -> LegacyIdleClusterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIdleClusterAudit) -> None:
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

    def list(self) -> list[LegacyIdleClusterAudit]:
        out: list[LegacyIdleClusterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_idle_cluster_audit_store() -> LegacyIdleClusterAuditStore:
    return MemoryLegacyIdleClusterAuditStore(items={}, order=[])


@dataclass
class CachedLegacyIdleClusterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIdleClusterAuditStore
    entries: dict[str, LegacyIdleClusterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIdleClusterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIdleClusterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIdleClusterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIdleClusterAudit]:
        return self.inner.list()


def new_cached_legacy_idle_cluster_audit_store(
    inner: MemoryLegacyIdleClusterAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyIdleClusterAuditStore:
    return CachedLegacyIdleClusterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIdleClusterAuditQuery:
    """Selects legacy idle cluster audits. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIdleClusterAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIdleClusterAudit]) -> list[LegacyIdleClusterAudit]:
        matched: list[LegacyIdleClusterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_idle_cluster_audits(
    store: LegacyIdleClusterAuditStore,
    query: LegacyIdleClusterAuditQuery,
) -> list[LegacyIdleClusterAudit]:
    return query.apply(store.list())


class LegacyIdleClusterAuditAdjuster(Protocol):
    """One step of the legacy idle cluster audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyIdleClusterAudit, value: float) -> float: ...


@dataclass
class CapLegacyIdleClusterAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyIdleClusterAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyIdleClusterAuditCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: LegacyIdleClusterAudit, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PercentLegacyIdleClusterAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyIdleClusterAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyIdleClusterAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyIdleClusterAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyIdleClusterAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyIdleClusterAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLegacyIdleClusterAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyIdleClusterAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyIdleClusterAuditEngine:
    """Runs the legacy idle cluster audit steps in order and keeps a trace of each."""

    steps: list[LegacyIdleClusterAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyIdleClusterAudit) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyIdleClusterAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_idle_cluster_audit_engine() -> LegacyIdleClusterAuditEngine:
    return LegacyIdleClusterAuditEngine(
        steps=[CapLegacyIdleClusterAuditAdjuster(cap=16920.0), LegacyIdleClusterAuditCostOffsetAdjuster(weight=0.85), PercentLegacyIdleClusterAuditAdjuster(percent=2.2), TieredLegacyIdleClusterAuditAdjuster(bounds=[3551.0, 8924.0, 9558.0, 9619.0], rates=[1.01, 1.14, 1.12, 0.99]), MinimumLegacyIdleClusterAuditAdjuster(minimum=35.9), RoundingLegacyIdleClusterAuditAdjuster(step=0.5)],
        trace=[],
        floor=2.7,
        ceiling=89909.3,
    )


@dataclass
class LegacyIdleClusterAuditView:
    """How screens and exports show a legacy idle cluster audit."""

    code: str
    label: str
    amount: str
    partition: str
    cost: str
    owner_id: str
    active: str
    status_label: str


def to_legacy_idle_cluster_audit_view(item: LegacyIdleClusterAudit) -> LegacyIdleClusterAuditView:
    return LegacyIdleClusterAuditView(
        code=item.code,
        label=truncate(item.label, 64),
        amount=format(item.amount, ".2f"),
        partition=item.partition,
        cost=format(item.cost, ".2f"),
        owner_id=item.owner_id,
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_idle_cluster_audit_views(items: list[LegacyIdleClusterAudit]) -> list[LegacyIdleClusterAuditView]:
    views: list[LegacyIdleClusterAuditView] = []
    for item in items:
        views.append(to_legacy_idle_cluster_audit_view(item))
    return views


def sum_legacy_idle_cluster_audit_view(view: LegacyIdleClusterAuditView) -> float:
    parsed_amount = float(view.amount)
    parsed_cost = float(view.cost)
    return parsed_amount + parsed_cost


def legacy_idle_cluster_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46627.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46627.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_idle_cluster_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
