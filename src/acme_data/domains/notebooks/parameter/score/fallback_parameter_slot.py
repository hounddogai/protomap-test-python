"""Fallback parameter slots: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackParameterSlotStatus(StrEnum):
    """Where a fallback parameter slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackParameterSlot:
    """The record of a fallback parameter slot and its current status."""

    code: str
    label: str
    owner_id: str
    limit: int
    external_ref: str
    watermark: int
    ends_at: int
    minimum: float
    schema_version: int
    amount: float
    capacity: int
    status: FallbackParameterSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterSlotStatus) -> bool:
        match self.status:
            case FallbackParameterSlotStatus.REQUESTED:
                return next_ == FallbackParameterSlotStatus.EXPIRED
            case FallbackParameterSlotStatus.GRANTED:
                return next_ == FallbackParameterSlotStatus.EXPIRED
            case FallbackParameterSlotStatus.REVOKED:
                match next_:
                    case FallbackParameterSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackParameterSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'fallback parameter slot'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.watermark) - float(self.schema_version), 2)

    def copy(self) -> FallbackParameterSlot:
        return FallbackParameterSlot(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            limit=self.limit,
            external_ref=self.external_ref,
            watermark=self.watermark,
            ends_at=self.ends_at,
            minimum=self.minimum,
            schema_version=self.schema_version,
            amount=self.amount,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_parameter_slot(code: str, label: str) -> FallbackParameterSlot:
    """Starts a fallback parameter slot in status requested."""
    return FallbackParameterSlot(
        code=code,
        label=label,
        owner_id="",
        limit=0,
        external_ref="",
        watermark=0,
        ends_at=0,
        minimum=0.0,
        schema_version=0,
        amount=0.0,
        capacity=0,
        status=FallbackParameterSlotStatus.REQUESTED,
    )


class FallbackParameterSlotRule(Protocol):
    """A rule a fallback parameter slot must pass. Check returns its problems, or none."""

    def check(self, item: FallbackParameterSlot) -> list[str]: ...


@dataclass
class FallbackParameterSlotRequiredCodeRule:
    message: str

    def check(self, item: FallbackParameterSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackParameterSlotEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackParameterSlot) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackParameterSlotOwnerIdLengthRule:
    max_length: int

    def check(self, item: FallbackParameterSlot) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterSlotRequiredOwnerIdRule:
    message: str

    def check(self, item: FallbackParameterSlot) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackParameterSlotValidator:
    """Runs every rule of a fallback parameter slot."""

    rules: list[FallbackParameterSlotRule]

    def validate(self, item: FallbackParameterSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackParameterSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackParameterSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_parameter_slot_validator() -> FallbackParameterSlotValidator:
    return FallbackParameterSlotValidator(
        rules=[FallbackParameterSlotRequiredCodeRule(message="fallback parameter slot needs a value"), FallbackParameterSlotEndsAtRangeRule(min=255, max=255), FallbackParameterSlotOwnerIdLengthRule(max_length=1000), FallbackParameterSlotRequiredOwnerIdRule(message="fallback parameter slot needs this field")],
    )


class FallbackParameterSlotStore(Protocol):
    """Keeps fallback parameter slots by code."""

    def find(self, code: str) -> FallbackParameterSlot | None: ...

    def save(self, item: FallbackParameterSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackParameterSlot]: ...


@dataclass
class MemoryFallbackParameterSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackParameterSlot]
    order: list[str]

    def find(self, code: str) -> FallbackParameterSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackParameterSlot) -> None:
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

    def list(self) -> list[FallbackParameterSlot]:
        out: list[FallbackParameterSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_parameter_slot_store() -> FallbackParameterSlotStore:
    return MemoryFallbackParameterSlotStore(items={}, order=[])


@dataclass
class CachedFallbackParameterSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackParameterSlotStore
    entries: dict[str, FallbackParameterSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackParameterSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackParameterSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackParameterSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackParameterSlot]:
        return self.inner.list()


def new_cached_fallback_parameter_slot_store(
    inner: MemoryFallbackParameterSlotStore,
    ttl: int,
    clock: Clock,
) -> FallbackParameterSlotStore:
    return CachedFallbackParameterSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackParameterSlotQuery:
    """Selects fallback parameter slots. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackParameterSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackParameterSlot]) -> list[FallbackParameterSlot]:
        matched: list[FallbackParameterSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_parameter_slots(
    store: FallbackParameterSlotStore,
    query: FallbackParameterSlotQuery,
) -> list[FallbackParameterSlot]:
    return query.apply(store.list())


class FallbackParameterSlotModifier(Protocol):
    """One step of the fallback parameter slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackParameterSlot, value: float) -> float: ...


@dataclass
class RoundingFallbackParameterSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackParameterSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackParameterSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackParameterSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelFallbackParameterSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackParameterSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackParameterSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackParameterSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackParameterSlotEngine:
    """Runs the fallback parameter slot steps in order and keeps a trace of each."""

    steps: list[FallbackParameterSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackParameterSlot) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[FallbackParameterSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_parameter_slot_engine(flags: Registry) -> FallbackParameterSlotEngine:
    return FallbackParameterSlotEngine(
        steps=[RoundingFallbackParameterSlotAdjuster(step=0.5), FlaggedFallbackParameterSlotAdjuster(flags=flags, flag="fallback-parameter-slot-legacy", percent=-6.0), LabelFallbackParameterSlotAdjuster(factors={"west": 1.07, "south": 1.27, "east": 0.84}), TieredFallbackParameterSlotAdjuster(bounds=[544.0, 1407.0], rates=[1.1, 1.01])],
        trace=[],
        floor=2.7,
        ceiling=50715.1,
    )


@dataclass
class FallbackParameterSlotReport:
    """Totals of fallback parameter slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_parameter_slot_report(
    title: str,
    items: list[FallbackParameterSlot],
    clock: Clock,
) -> FallbackParameterSlotReport:
    groups: dict[str, list[FallbackParameterSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackParameterSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return FallbackParameterSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackParameterSlotService:
    """Moves fallback parameter slots through their life cycle and keeps a journal of what it did."""

    store: FallbackParameterSlotStore
    validator: FallbackParameterSlotValidator
    clock: Clock
    journal: list[str]
    engine: FallbackParameterSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackParameterSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackParameterSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter slot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_parameter_slot_service(
    store: FallbackParameterSlotStore,
    clock: Clock,
    flags: Registry,
) -> FallbackParameterSlotService:
    return FallbackParameterSlotService(
        store=store,
        validator=default_fallback_parameter_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_parameter_slot_engine(flags),
    )


def fallback_parameter_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def fallback_parameter_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
