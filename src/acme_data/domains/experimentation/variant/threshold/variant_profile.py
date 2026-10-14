"""Variant profiles: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class VariantProfileStatus(StrEnum):
    """Where a variant profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class VariantProfile:
    """A variant profile as the variant team keeps it."""

    code: str
    name: str
    revision: int
    capacity: int
    label: str
    expires_at: int
    notes: str
    quantity: int
    job_id: str
    ends_at: int
    status: VariantProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: VariantProfileStatus) -> bool:
        match self.status:
            case VariantProfileStatus.PROPOSED:
                return next_ == VariantProfileStatus.WITHDRAWN
            case VariantProfileStatus.APPROVED:
                match next_:
                    case VariantProfileStatus.REJECTED | VariantProfileStatus.WITHDRAWN:
                        return True
                return False
            case VariantProfileStatus.REJECTED:
                match next_:
                    case VariantProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: VariantProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'variant profile'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.expires_at) * float(self.quantity), 2)

    def copy(self) -> VariantProfile:
        return VariantProfile(
            code=self.code,
            name=self.name,
            revision=self.revision,
            capacity=self.capacity,
            label=self.label,
            expires_at=self.expires_at,
            notes=self.notes,
            quantity=self.quantity,
            job_id=self.job_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_variant_profile(code: str, name: str) -> VariantProfile:
    """Starts a variant profile in status proposed."""
    return VariantProfile(
        code=code,
        name=name,
        revision=0,
        capacity=0,
        label="",
        expires_at=0,
        notes="",
        quantity=0,
        job_id="",
        ends_at=0,
        status=VariantProfileStatus.PROPOSED,
    )


class VariantProfileStore(Protocol):
    """Keeps variant profiles by code."""

    def find(self, code: str) -> VariantProfile | None: ...

    def save(self, item: VariantProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantProfile]: ...


@dataclass
class MemoryVariantProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantProfile]
    order: list[str]

    def find(self, code: str) -> VariantProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantProfile) -> None:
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

    def list(self) -> list[VariantProfile]:
        out: list[VariantProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_profile_store() -> VariantProfileStore:
    return MemoryVariantProfileStore(items={}, order=[])


@dataclass
class CachedVariantProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantProfileStore
    entries: dict[str, VariantProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantProfile]:
        return self.inner.list()


def new_cached_variant_profile_store(
    inner: MemoryVariantProfileStore,
    ttl: int,
    clock: Clock,
) -> VariantProfileStore:
    return CachedVariantProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantProfileQuery:
    """Selects variant profiles. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantProfile]) -> list[VariantProfile]:
        matched: list[VariantProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_profiles(store: VariantProfileStore, query: VariantProfileQuery) -> list[VariantProfile]:
    return query.apply(store.list())


class VariantProfileStep(Protocol):
    """One step of the variant profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantProfile, value: float) -> float: ...


@dataclass
class MinimumVariantProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class VariantProfileCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: VariantProfile, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingVariantProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentVariantProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameVariantProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: VariantProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantProfileEngine:
    """Runs the variant profile steps in order and keeps a trace of each."""

    steps: list[VariantProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantProfile) -> float:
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

    def evaluate_all(self, items: list[VariantProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_profile_engine() -> VariantProfileEngine:
    return VariantProfileEngine(
        steps=[MinimumVariantProfileAdjuster(minimum=16.2), VariantProfileCapacityOffsetAdjuster(weight=1.17), RoundingVariantProfileAdjuster(step=0.05), PercentVariantProfileAdjuster(percent=21.9), NameVariantProfileAdjuster(factors={"online": 1.03, "west": 0.74, "central": 0.87})],
        trace=[],
        floor=3.0,
        ceiling=18812.5,
    )


def variant_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def variant_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def variant_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def variant_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76259.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76259.0:
            break
        spent += amount
        accepted += 1
    return accepted
