"""Weighted variant cycles: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedVariantCycleStatus(StrEnum):
    """Where a weighted variant cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedVariantCycle:
    """One weighted variant cycle, with what the planners need to act on it."""

    code: str
    label: str
    category: str
    external_ref: str
    expires_at: int
    status: WeightedVariantCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedVariantCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedVariantCycleStatus) -> bool:
        match self.status:
            case WeightedVariantCycleStatus.IDLE:
                match next_:
                    case WeightedVariantCycleStatus.STOPPED:
                        return True
                return False
            case WeightedVariantCycleStatus.WARMING:
                return next_ == WeightedVariantCycleStatus.DRAINING or next_ == WeightedVariantCycleStatus.STOPPED
            case WeightedVariantCycleStatus.READY:
                match next_:
                    case WeightedVariantCycleStatus.DRAINING | WeightedVariantCycleStatus.STOPPED:
                        return True
                return False
            case WeightedVariantCycleStatus.DRAINING:
                match next_:
                    case WeightedVariantCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedVariantCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted variant cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> WeightedVariantCycle:
        return WeightedVariantCycle(
            code=self.code,
            label=self.label,
            category=self.category,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_variant_cycle(code: str, label: str) -> WeightedVariantCycle:
    """Starts a weighted variant cycle in status idle."""
    return WeightedVariantCycle(
        code=code,
        label=label,
        category="",
        external_ref="",
        expires_at=0,
        status=WeightedVariantCycleStatus.IDLE,
    )


class WeightedVariantCycleRule(Protocol):
    """A rule a weighted variant cycle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedVariantCycle) -> list[str]: ...


@dataclass
class WeightedVariantCycleLabelLengthRule:
    max_length: int

    def check(self, item: WeightedVariantCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedVariantCycleRequiredCodeRule:
    message: str

    def check(self, item: WeightedVariantCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantCycleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedVariantCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedVariantCycleRequiredExternalRefRule:
    message: str

    def check(self, item: WeightedVariantCycle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantCycleValidator:
    """Runs every rule of a weighted variant cycle."""

    rules: list[WeightedVariantCycleRule]

    def validate(self, item: WeightedVariantCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedVariantCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedVariantCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_variant_cycle_validator() -> WeightedVariantCycleValidator:
    return WeightedVariantCycleValidator(
        rules=[WeightedVariantCycleLabelLengthRule(max_length=120), WeightedVariantCycleRequiredCodeRule(message="weighted variant cycle needs this field"), WeightedVariantCycleCodePrefixRule(prefix="OPS"), WeightedVariantCycleRequiredExternalRefRule(message="weighted variant cycle needs an entry")],
    )


class WeightedVariantCycleStore(Protocol):
    """Keeps weighted variant cycles by code."""

    def find(self, code: str) -> WeightedVariantCycle | None: ...

    def save(self, item: WeightedVariantCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedVariantCycle]: ...


@dataclass
class MemoryWeightedVariantCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedVariantCycle]
    order: list[str]

    def find(self, code: str) -> WeightedVariantCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedVariantCycle) -> None:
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

    def list(self) -> list[WeightedVariantCycle]:
        out: list[WeightedVariantCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_variant_cycle_store() -> WeightedVariantCycleStore:
    return MemoryWeightedVariantCycleStore(items={}, order=[])


@dataclass
class CachedWeightedVariantCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedVariantCycleStore
    entries: dict[str, WeightedVariantCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedVariantCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedVariantCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedVariantCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedVariantCycle]:
        return self.inner.list()


def new_cached_weighted_variant_cycle_store(
    inner: MemoryWeightedVariantCycleStore,
    ttl: int,
    clock: Clock,
) -> WeightedVariantCycleStore:
    return CachedWeightedVariantCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedVariantCycleQuery:
    """Selects weighted variant cycles. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedVariantCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedVariantCycle]) -> list[WeightedVariantCycle]:
        matched: list[WeightedVariantCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_variant_cycles(
    store: WeightedVariantCycleStore,
    query: WeightedVariantCycleQuery,
) -> list[WeightedVariantCycle]:
    return query.apply(store.list())


def weighted_variant_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_variant_cycle(score: float) -> str:
    """Names the band a weighted variant cycle score falls in."""
    if score < 16.5:
        return "medium"
    if score < 43.2:
        return "ok"
    return "minimal"


def weighted_variant_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
