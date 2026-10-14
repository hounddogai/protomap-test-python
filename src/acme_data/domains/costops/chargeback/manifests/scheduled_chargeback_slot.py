"""Scheduled chargeback slots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ScheduledChargebackSlotStatus(StrEnum):
    """Where a scheduled chargeback slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledChargebackSlot:
    """One scheduled chargeback slot, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    expires_at: int
    rate: float
    status: ScheduledChargebackSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledChargebackSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledChargebackSlotStatus) -> bool:
        match self.status:
            case ScheduledChargebackSlotStatus.DRAFT:
                match next_:
                    case ScheduledChargebackSlotStatus.ACTIVE:
                        return True
                return False
            case ScheduledChargebackSlotStatus.PENDING:
                match next_:
                    case ScheduledChargebackSlotStatus.SUSPENDED | ScheduledChargebackSlotStatus.CLOSED:
                        return True
                return False
            case ScheduledChargebackSlotStatus.ACTIVE:
                match next_:
                    case ScheduledChargebackSlotStatus.CLOSED:
                        return True
                return False
            case ScheduledChargebackSlotStatus.SUSPENDED:
                return next_ == ScheduledChargebackSlotStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledChargebackSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled chargeback slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) - self.rate, 2)

    def copy(self) -> ScheduledChargebackSlot:
        return ScheduledChargebackSlot(
            code=self.code,
            name=self.name,
            approved=self.approved,
            expires_at=self.expires_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_chargeback_slot(code: str, name: str) -> ScheduledChargebackSlot:
    """Starts a scheduled chargeback slot in status draft."""
    return ScheduledChargebackSlot(
        code=code,
        name=name,
        approved=False,
        expires_at=0,
        rate=0.0,
        status=ScheduledChargebackSlotStatus.DRAFT,
    )


class ScheduledChargebackSlotRule(Protocol):
    """A rule a scheduled chargeback slot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledChargebackSlot) -> list[str]: ...


@dataclass
class ScheduledChargebackSlotNameLengthRule:
    max_length: int

    def check(self, item: ScheduledChargebackSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledChargebackSlotCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledChargebackSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledChargebackSlotApprovedGuardRule:
    limit: int

    def check(self, item: ScheduledChargebackSlot) -> list[str]:
        if item.approved and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class ScheduledChargebackSlotRequiredCodeRule:
    message: str

    def check(self, item: ScheduledChargebackSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackSlotCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledChargebackSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledChargebackSlotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledChargebackSlot) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledChargebackSlotValidator:
    """Runs every rule of a scheduled chargeback slot."""

    rules: list[ScheduledChargebackSlotRule]

    def validate(self, item: ScheduledChargebackSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledChargebackSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledChargebackSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_chargeback_slot_validator() -> ScheduledChargebackSlotValidator:
    return ScheduledChargebackSlotValidator(
        rules=[ScheduledChargebackSlotNameLengthRule(max_length=255), ScheduledChargebackSlotCodeLengthRule(max_length=120), ScheduledChargebackSlotApprovedGuardRule(limit=1000), ScheduledChargebackSlotRequiredCodeRule(message="scheduled chargeback slot needs this field"), ScheduledChargebackSlotCodePrefixRule(prefix="OPS"), ScheduledChargebackSlotExpiresAtRangeRule(min=32, max=86400)],
    )


class ScheduledChargebackSlotStore(Protocol):
    """Keeps scheduled chargeback slots by code."""

    def find(self, code: str) -> ScheduledChargebackSlot | None: ...

    def save(self, item: ScheduledChargebackSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledChargebackSlot]: ...


@dataclass
class MemoryScheduledChargebackSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledChargebackSlot]
    order: list[str]

    def find(self, code: str) -> ScheduledChargebackSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledChargebackSlot) -> None:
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

    def list(self) -> list[ScheduledChargebackSlot]:
        out: list[ScheduledChargebackSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_chargeback_slot_store() -> ScheduledChargebackSlotStore:
    return MemoryScheduledChargebackSlotStore(items={}, order=[])


@dataclass
class CachedScheduledChargebackSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledChargebackSlotStore
    entries: dict[str, ScheduledChargebackSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledChargebackSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledChargebackSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledChargebackSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledChargebackSlot]:
        return self.inner.list()


def new_cached_scheduled_chargeback_slot_store(
    inner: MemoryScheduledChargebackSlotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledChargebackSlotStore:
    return CachedScheduledChargebackSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledChargebackSlotQuery:
    """Selects scheduled chargeback slots. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledChargebackSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledChargebackSlot]) -> list[ScheduledChargebackSlot]:
        matched: list[ScheduledChargebackSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_chargeback_slots(
    store: ScheduledChargebackSlotStore,
    query: ScheduledChargebackSlotQuery,
) -> list[ScheduledChargebackSlot]:
    return query.apply(store.list())


class ScheduledChargebackSlotFactor(Protocol):
    """One step of the scheduled chargeback slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledChargebackSlot, value: float) -> float: ...


@dataclass
class MinimumScheduledChargebackSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledChargebackSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledChargebackSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledChargebackSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameScheduledChargebackSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledChargebackSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledChargebackSlotEngine:
    """Runs the scheduled chargeback slot steps in order and keeps a trace of each."""

    steps: list[ScheduledChargebackSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledChargebackSlot) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledChargebackSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_chargeback_slot_engine() -> ScheduledChargebackSlotEngine:
    return ScheduledChargebackSlotEngine(
        steps=[MinimumScheduledChargebackSlotAdjuster(minimum=48.7), CapScheduledChargebackSlotAdjuster(cap=4317.0), NameScheduledChargebackSlotAdjuster(factors={"east": 1.39})],
        trace=[],
        floor=3.0,
        ceiling=88329.0,
    )


def scheduled_chargeback_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def scheduled_chargeback_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
