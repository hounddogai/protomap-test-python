"""Steward targets: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.summary.tiered_classification_reservation import (
    TieredClassificationReservation,
    classify_tiered_classification_reservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StewardTargetStatus(StrEnum):
    """Where a steward target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardTarget:
    """A steward target as the steward team keeps it."""

    code: str
    name: str
    title: str
    ends_at: int
    grace_days: int
    status: StewardTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardTargetStatus) -> bool:
        match self.status:
            case StewardTargetStatus.REQUESTED:
                return next_ == StewardTargetStatus.REVOKED or next_ == StewardTargetStatus.EXPIRED
            case StewardTargetStatus.GRANTED:
                return next_ == StewardTargetStatus.REVOKED or next_ == StewardTargetStatus.EXPIRED
            case StewardTargetStatus.REVOKED:
                return next_ == StewardTargetStatus.EXPIRED
        return False

    def move_to(self, next_: StewardTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) + float(self.ends_at), 2)

    def copy(self) -> StewardTarget:
        return StewardTarget(
            code=self.code,
            name=self.name,
            title=self.title,
            ends_at=self.ends_at,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_steward_target(code: str, name: str) -> StewardTarget:
    """Starts a steward target in status requested."""
    return StewardTarget(
        code=code,
        name=name,
        title="",
        ends_at=0,
        grace_days=0,
        status=StewardTargetStatus.REQUESTED,
    )


class StewardTargetStore(Protocol):
    """Keeps steward targets by code."""

    def find(self, code: str) -> StewardTarget | None: ...

    def save(self, item: StewardTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardTarget]: ...


@dataclass
class MemoryStewardTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardTarget]
    order: list[str]

    def find(self, code: str) -> StewardTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardTarget) -> None:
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

    def list(self) -> list[StewardTarget]:
        out: list[StewardTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_target_store() -> StewardTargetStore:
    return MemoryStewardTargetStore(items={}, order=[])


@dataclass
class CachedStewardTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardTargetStore
    entries: dict[str, StewardTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardTarget]:
        return self.inner.list()


def new_cached_steward_target_store(inner: MemoryStewardTargetStore, ttl: int, clock: Clock) -> StewardTargetStore:
    return CachedStewardTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardTargetQuery:
    """Selects steward targets. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardTarget]) -> list[StewardTarget]:
        matched: list[StewardTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_targets(store: StewardTargetStore, query: StewardTargetQuery) -> list[StewardTarget]:
    return query.apply(store.list())


class StewardTargetStep(Protocol):
    """One step of the steward target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardTarget, value: float) -> float: ...


@dataclass
class MinimumStewardTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStewardTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStewardTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStewardTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardTargetEngine:
    """Runs the steward target steps in order and keeps a trace of each."""

    steps: list[StewardTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardTarget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_target_engine(flags: Registry) -> StewardTargetEngine:
    return StewardTargetEngine(
        steps=[MinimumStewardTargetAdjuster(minimum=28.6), FlaggedStewardTargetAdjuster(flags=flags, flag="steward-target-batched", percent=-3.4), TieredStewardTargetAdjuster(bounds=[825.0, 7661.0, 9134.0], rates=[1.07, 0.82, 0.9]), RoundingStewardTargetAdjuster(step=0.1)],
        trace=[],
        floor=2.5,
        ceiling=23629.8,
    )


def steward_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_steward_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def steward_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31461.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31461.0:
            break
        spent += amount
        accepted += 1
    return accepted


def steward_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_tiered_classification_reservations_for_target(
    items: list[TieredClassificationReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_steward_targets_from_reservation(items: list[TieredClassificationReservation]) -> list[StewardTarget]:
    out: list[StewardTarget] = []
    for item in items:
        derived = new_steward_target(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_steward_target(item: StewardTarget) -> str:
    return classify_tiered_classification_reservation(item.net_exposure())
