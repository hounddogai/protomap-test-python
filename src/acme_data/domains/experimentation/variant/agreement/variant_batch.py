"""Variant batches: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class VariantBatchStatus(StrEnum):
    """Where a variant batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantBatch:
    """A variant batch. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    title: str
    drift: float
    description: str
    quantity: int
    status: VariantBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantBatchStatus) -> bool:
        match self.status:
            case VariantBatchStatus.REQUESTED:
                match next_:
                    case VariantBatchStatus.GRANTED | VariantBatchStatus.REVOKED:
                        return True
                return False
            case VariantBatchStatus.GRANTED:
                match next_:
                    case VariantBatchStatus.REVOKED | VariantBatchStatus.EXPIRED:
                        return True
                return False
            case VariantBatchStatus.REVOKED:
                match next_:
                    case VariantBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) + self.drift, 2)

    def copy(self) -> VariantBatch:
        return VariantBatch(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            title=self.title,
            drift=self.drift,
            description=self.description,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_batch(code: str, label: str) -> VariantBatch:
    """Starts a variant batch in status requested."""
    return VariantBatch(
        code=code,
        label=label,
        expires_at=0,
        title="",
        drift=0.0,
        description="",
        quantity=0,
        status=VariantBatchStatus.REQUESTED,
    )


class VariantBatchRule(Protocol):
    """A rule a variant batch must pass. Check returns its problems, or none."""

    def check(self, item: VariantBatch) -> list[str]: ...


@dataclass
class VariantBatchQuantityRangeRule:
    min: int
    max: int

    def check(self, item: VariantBatch) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantBatchExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: VariantBatch) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantBatchTitleLengthRule:
    max_length: int

    def check(self, item: VariantBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantBatchValidator:
    """Runs every rule of a variant batch."""

    rules: list[VariantBatchRule]

    def validate(self, item: VariantBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_batch_validator() -> VariantBatchValidator:
    return VariantBatchValidator(
        rules=[VariantBatchQuantityRangeRule(min=32, max=64), VariantBatchExpiresAtRangeRule(min=16, max=64), VariantBatchTitleLengthRule(max_length=16)],
    )


class VariantBatchStore(Protocol):
    """Keeps variant batches by code."""

    def find(self, code: str) -> VariantBatch | None: ...

    def save(self, item: VariantBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantBatch]: ...


@dataclass
class MemoryVariantBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantBatch]
    order: list[str]

    def find(self, code: str) -> VariantBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantBatch) -> None:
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

    def list(self) -> list[VariantBatch]:
        out: list[VariantBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_batch_store() -> VariantBatchStore:
    return MemoryVariantBatchStore(items={}, order=[])


@dataclass
class CachedVariantBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantBatchStore
    entries: dict[str, VariantBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantBatch]:
        return self.inner.list()


def new_cached_variant_batch_store(inner: MemoryVariantBatchStore, ttl: int, clock: Clock) -> VariantBatchStore:
    return CachedVariantBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantBatchQuery:
    """Selects variant batches. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantBatch]) -> list[VariantBatch]:
        matched: list[VariantBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_batches(store: VariantBatchStore, query: VariantBatchQuery) -> list[VariantBatch]:
    return query.apply(store.list())


class VariantBatchStep(Protocol):
    """One step of the variant batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantBatch, value: float) -> float: ...


@dataclass
class TieredVariantBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumVariantBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentVariantBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingVariantBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedVariantBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantBatchEngine:
    """Runs the variant batch steps in order and keeps a trace of each."""

    steps: list[VariantBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: VariantBatch) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[VariantBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_variant_batch_engine(flags: Registry) -> VariantBatchEngine:
    return VariantBatchEngine(
        steps=[TieredVariantBatchAdjuster(bounds=[2574.0, 3168.0, 6588.0], rates=[1.07, 1.14, 1.02]), MinimumVariantBatchAdjuster(minimum=13.1), PercentVariantBatchAdjuster(percent=7.0), RoundingVariantBatchAdjuster(step=0.05), FlaggedVariantBatchAdjuster(flags=flags, flag="variant-batch-seasonal", percent=1.5)],
        trace=[],
        floor=4.0,
        ceiling=38611.5,
    )


@dataclass
class VariantBatchManager:
    """Moves variant batches through their life cycle and keeps a journal of what it did."""

    store: VariantBatchStore
    validator: VariantBatchValidator
    clock: Clock
    journal: list[str]
    engine: VariantBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantBatchStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantBatchStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant batch {code} not found")
        result = self.engine.compute(item)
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


def new_variant_batch_manager(store: VariantBatchStore, clock: Clock, flags: Registry) -> VariantBatchManager:
    return VariantBatchManager(
        store=store,
        validator=default_variant_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_batch_engine(flags),
    )


def normalize_variant_batch_code(code: str) -> str:
    """Puts a variant batch code in its canonical VB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VB-"):
        return clean
    return f"VB-{clean.replace(' ', '-')}"


def merge_variant_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def variant_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
