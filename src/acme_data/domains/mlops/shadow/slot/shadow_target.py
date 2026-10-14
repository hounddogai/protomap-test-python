"""Shadow targets: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.audit.global_evaluation_plan import (
    GlobalEvaluationPlan,
    normalize_global_evaluation_plan_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class ShadowTargetStatus(StrEnum):
    """Where a shadow target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ShadowTarget:
    """The record of a shadow target and its current status."""

    code: str
    name: str
    cost: float
    currency: str
    minimum: float
    country: str
    attributes: dict[str, str]
    sample_rate: float
    drift: float
    status: ShadowTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ShadowTargetStatus) -> bool:
        match self.status:
            case ShadowTargetStatus.NEW:
                return next_ == ShadowTargetStatus.RUNNING or next_ == ShadowTargetStatus.DONE
            case ShadowTargetStatus.QUEUED:
                match next_:
                    case ShadowTargetStatus.RUNNING:
                        return True
                return False
            case ShadowTargetStatus.RUNNING:
                return next_ == ShadowTargetStatus.DONE or next_ == ShadowTargetStatus.FAILED
            case ShadowTargetStatus.DONE:
                return next_ == ShadowTargetStatus.FAILED
        return False

    def move_to(self, next_: ShadowTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'shadow target'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.drift * self.minimum, 2)

    def copy(self) -> ShadowTarget:
        return ShadowTarget(
            code=self.code,
            name=self.name,
            cost=self.cost,
            currency=self.currency,
            minimum=self.minimum,
            country=self.country,
            attributes=self.attributes,
            sample_rate=self.sample_rate,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_shadow_target(code: str, name: str) -> ShadowTarget:
    """Starts a shadow target in status new."""
    return ShadowTarget(
        code=code,
        name=name,
        cost=0.0,
        currency="",
        minimum=0.0,
        country="",
        attributes={},
        sample_rate=0.0,
        drift=0.0,
        status=ShadowTargetStatus.NEW,
    )


class ShadowTargetStore(Protocol):
    """Keeps shadow targets by code."""

    def find(self, code: str) -> ShadowTarget | None: ...

    def save(self, item: ShadowTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowTarget]: ...


@dataclass
class MemoryShadowTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowTarget]
    order: list[str]

    def find(self, code: str) -> ShadowTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowTarget) -> None:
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

    def list(self) -> list[ShadowTarget]:
        out: list[ShadowTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_target_store() -> ShadowTargetStore:
    return MemoryShadowTargetStore(items={}, order=[])


@dataclass
class CachedShadowTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowTargetStore
    entries: dict[str, ShadowTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowTarget]:
        return self.inner.list()


def new_cached_shadow_target_store(inner: MemoryShadowTargetStore, ttl: int, clock: Clock) -> ShadowTargetStore:
    return CachedShadowTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowTargetQuery:
    """Selects shadow targets. Empty fields match all."""

    country: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowTarget]) -> list[ShadowTarget]:
        matched: list[ShadowTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_targets(store: ShadowTargetStore, query: ShadowTargetQuery) -> list[ShadowTarget]:
    return query.apply(store.list())


def merge_shadow_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def shadow_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85530.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85530.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_evaluation_plans_for_target(items: list[GlobalEvaluationPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_shadow_targets_from_plan(items: list[GlobalEvaluationPlan]) -> list[ShadowTarget]:
    out: list[ShadowTarget] = []
    for item in items:
        derived = new_shadow_target(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_shadow_target(item: ShadowTarget) -> str:
    return normalize_global_evaluation_plan_code(item.code)
