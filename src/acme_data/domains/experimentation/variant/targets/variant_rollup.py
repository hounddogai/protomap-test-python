"""Variant rollups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class VariantRollupStatus(StrEnum):
    """Where a variant rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class VariantRollup:
    """A variant rollup as the variant team keeps it."""

    code: str
    name: str
    expires_at: int
    quantity: int
    description: str
    created_at: int
    minimum: float
    duration_minutes: int
    status: VariantRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: VariantRollupStatus) -> bool:
        match self.status:
            case VariantRollupStatus.PLANNED:
                return next_ == VariantRollupStatus.SCHEDULED
            case VariantRollupStatus.SCHEDULED:
                match next_:
                    case VariantRollupStatus.CANCELLED:
                        return True
                return False
            case VariantRollupStatus.IN_PROGRESS:
                match next_:
                    case VariantRollupStatus.COMPLETED | VariantRollupStatus.CANCELLED:
                        return True
                return False
            case VariantRollupStatus.COMPLETED:
                match next_:
                    case VariantRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'variant rollup'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.created_at), 2)

    def copy(self) -> VariantRollup:
        return VariantRollup(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            quantity=self.quantity,
            description=self.description,
            created_at=self.created_at,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_variant_rollup(code: str, name: str) -> VariantRollup:
    """Starts a variant rollup in status planned."""
    return VariantRollup(
        code=code,
        name=name,
        expires_at=0,
        quantity=0,
        description="",
        created_at=0,
        minimum=0.0,
        duration_minutes=0,
        status=VariantRollupStatus.PLANNED,
    )


class VariantRollupRule(Protocol):
    """A rule a variant rollup must pass. Check returns its problems, or none."""

    def check(self, item: VariantRollup) -> list[str]: ...


@dataclass
class VariantRollupRequiredCodeRule:
    message: str

    def check(self, item: VariantRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantRollupQuantityRangeRule:
    min: int
    max: int

    def check(self, item: VariantRollup) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class VariantRollupMinimumRangeRule:
    min: float
    max: float

    def check(self, item: VariantRollup) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantRollupValidator:
    """Runs every rule of a variant rollup."""

    rules: list[VariantRollupRule]

    def validate(self, item: VariantRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_rollup_validator() -> VariantRollupValidator:
    return VariantRollupValidator(
        rules=[VariantRollupRequiredCodeRule(message="variant rollup needs an entry"), VariantRollupQuantityRangeRule(min=32, max=120), VariantRollupMinimumRangeRule(min=8.7, max=1614.6)],
    )


class VariantRollupStore(Protocol):
    """Keeps variant rollups by code."""

    def find(self, code: str) -> VariantRollup | None: ...

    def save(self, item: VariantRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantRollup]: ...


@dataclass
class MemoryVariantRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantRollup]
    order: list[str]

    def find(self, code: str) -> VariantRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantRollup) -> None:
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

    def list(self) -> list[VariantRollup]:
        out: list[VariantRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_rollup_store() -> VariantRollupStore:
    return MemoryVariantRollupStore(items={}, order=[])


@dataclass
class CachedVariantRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantRollupStore
    entries: dict[str, VariantRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantRollup]:
        return self.inner.list()


def new_cached_variant_rollup_store(inner: MemoryVariantRollupStore, ttl: int, clock: Clock) -> VariantRollupStore:
    return CachedVariantRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantRollupQuery:
    """Selects variant rollups. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantRollup]) -> list[VariantRollup]:
        matched: list[VariantRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_rollups(store: VariantRollupStore, query: VariantRollupQuery) -> list[VariantRollup]:
    return query.apply(store.list())


class VariantRollupAdjuster(Protocol):
    """One step of the variant rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantRollup, value: float) -> float: ...


@dataclass
class RoundingVariantRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapVariantRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class VariantRollupDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: VariantRollup, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumVariantRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class VariantRollupEngine:
    """Runs the variant rollup steps in order and keeps a trace of each."""

    steps: list[VariantRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantRollup) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_rollup_engine() -> VariantRollupEngine:
    return VariantRollupEngine(
        steps=[RoundingVariantRollupAdjuster(step=0.1), CapVariantRollupAdjuster(cap=7927.0), VariantRollupDurationMinutesOffsetAdjuster(weight=0.46), MinimumVariantRollupAdjuster(minimum=20.6)],
        trace=[],
        floor=3.6,
        ceiling=96554.2,
    )


@dataclass
class VariantRollupDesk:
    """Moves variant rollups through their life cycle and keeps a journal of what it did."""

    store: VariantRollupStore
    validator: VariantRollupValidator
    clock: Clock
    journal: list[str]
    engine: VariantRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant rollup {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_variant_rollup_desk(store: VariantRollupStore, clock: Clock) -> VariantRollupDesk:
    return VariantRollupDesk(
        store=store,
        validator=default_variant_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_rollup_engine(),
    )


def variant_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_variant_rollup_code(code: str) -> str:
    """Puts a variant rollup code in its canonical VR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VR-"):
        return clean
    return f"VR-{clean.replace(' ', '-')}"
