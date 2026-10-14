"""Variant segments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class VariantSegmentStatus(StrEnum):
    """Where a variant segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantSegment:
    """The record of a variant segment and its current status."""

    code: str
    label: str
    discount: float
    amount: float
    partition: str
    currency: str
    status: VariantSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantSegmentStatus) -> bool:
        match self.status:
            case VariantSegmentStatus.REQUESTED:
                match next_:
                    case VariantSegmentStatus.GRANTED:
                        return True
                return False
            case VariantSegmentStatus.GRANTED:
                match next_:
                    case VariantSegmentStatus.REVOKED | VariantSegmentStatus.EXPIRED:
                        return True
                return False
            case VariantSegmentStatus.REVOKED:
                return next_ == VariantSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: VariantSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'variant segment'} {self.code}"

    def net_value(self) -> float:
        return round(self.amount * self.discount, 2)

    def copy(self) -> VariantSegment:
        return VariantSegment(
            code=self.code,
            label=self.label,
            discount=self.discount,
            amount=self.amount,
            partition=self.partition,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_segment(code: str, label: str) -> VariantSegment:
    """Starts a variant segment in status requested."""
    return VariantSegment(
        code=code,
        label=label,
        discount=0.0,
        amount=0.0,
        partition="",
        currency="",
        status=VariantSegmentStatus.REQUESTED,
    )


class VariantSegmentRule(Protocol):
    """A rule a variant segment must pass. Check returns its problems, or none."""

    def check(self, item: VariantSegment) -> list[str]: ...


@dataclass
class VariantSegmentDiscountRangeRule:
    min: float
    max: float

    def check(self, item: VariantSegment) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class VariantSegmentRequiredCurrencyRule:
    message: str

    def check(self, item: VariantSegment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantSegmentAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: VariantSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is too long"]
        return []


@dataclass
class VariantSegmentRequiredPartitionRule:
    message: str

    def check(self, item: VariantSegment) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantSegmentValidator:
    """Runs every rule of a variant segment."""

    rules: list[VariantSegmentRule]

    def validate(self, item: VariantSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_segment_validator() -> VariantSegmentValidator:
    return VariantSegmentValidator(
        rules=[VariantSegmentDiscountRangeRule(min=3.5, max=1198.2), VariantSegmentRequiredCurrencyRule(message="variant segment needs this field"), VariantSegmentAllowedPartitionRule(allowed=["capped", "adaptive", "capped"]), VariantSegmentRequiredPartitionRule(message="variant segment needs an entry")],
    )


class VariantSegmentStore(Protocol):
    """Keeps variant segments by code."""

    def find(self, code: str) -> VariantSegment | None: ...

    def save(self, item: VariantSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantSegment]: ...


@dataclass
class MemoryVariantSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantSegment]
    order: list[str]

    def find(self, code: str) -> VariantSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantSegment) -> None:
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

    def list(self) -> list[VariantSegment]:
        out: list[VariantSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_segment_store() -> VariantSegmentStore:
    return MemoryVariantSegmentStore(items={}, order=[])


@dataclass
class CachedVariantSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantSegmentStore
    entries: dict[str, VariantSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantSegment]:
        return self.inner.list()


def new_cached_variant_segment_store(
    inner: MemoryVariantSegmentStore,
    ttl: int,
    clock: Clock,
) -> VariantSegmentStore:
    return CachedVariantSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantSegmentQuery:
    """Selects variant segments. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantSegment]) -> list[VariantSegment]:
        matched: list[VariantSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_segments(store: VariantSegmentStore, query: VariantSegmentQuery) -> list[VariantSegment]:
    return query.apply(store.list())


class VariantSegmentAdjuster(Protocol):
    """One step of the variant segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantSegment, value: float) -> float: ...


@dataclass
class FlaggedVariantSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumVariantSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapVariantSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class VariantSegmentEngine:
    """Runs the variant segment steps in order and keeps a trace of each."""

    steps: list[VariantSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: VariantSegment) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_variant_segment_engine(flags: Registry) -> VariantSegmentEngine:
    return VariantSegmentEngine(
        steps=[FlaggedVariantSegmentAdjuster(flags=flags, flag="variant-segment-fallback", percent=3.2), MinimumVariantSegmentAdjuster(minimum=27.2), CapVariantSegmentAdjuster(cap=13573.0)],
        trace=[],
        floor=2.6,
        ceiling=93548.9,
    )


@dataclass
class VariantSegmentDesk:
    """Moves variant segments through their life cycle and keeps a journal of what it did."""

    store: VariantSegmentStore
    validator: VariantSegmentValidator
    clock: Clock
    journal: list[str]
    engine: VariantSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantSegmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantSegmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_variant_segment_desk(store: VariantSegmentStore, clock: Clock, flags: Registry) -> VariantSegmentDesk:
    return VariantSegmentDesk(
        store=store,
        validator=default_variant_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_segment_engine(flags),
    )


def variant_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 207.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 207.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_variant_segment(score: float) -> str:
    """Names the band a variant segment score falls in."""
    if score < 58.6:
        return "medium"
    if score < 62.9:
        return "watch"
    return "ok"


def variant_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
