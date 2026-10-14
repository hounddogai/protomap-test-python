"""Schema cycles: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.variance.dead_letter_preference import (
    normalize_dead_letter_preference_code,
)
from acme_data.domains.streaming.dead_letter.variance.global_dead_letter_allocation import (
    GlobalDeadLetterAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SchemaCycleStatus(StrEnum):
    """Where a schema cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaCycle:
    """A schema cycle as the schema team keeps it."""

    code: str
    label: str
    tags: list[str]
    amount: float
    rate: float
    status: SchemaCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaCycleStatus) -> bool:
        match self.status:
            case SchemaCycleStatus.DRAFT:
                match next_:
                    case SchemaCycleStatus.SUSPENDED:
                        return True
                return False
            case SchemaCycleStatus.PENDING:
                return next_ == SchemaCycleStatus.ACTIVE
            case SchemaCycleStatus.ACTIVE:
                match next_:
                    case SchemaCycleStatus.SUSPENDED:
                        return True
                return False
            case SchemaCycleStatus.SUSPENDED:
                match next_:
                    case SchemaCycleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schema cycle'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(self.rate - self.amount, 2)

    def copy(self) -> SchemaCycle:
        return SchemaCycle(
            code=self.code,
            label=self.label,
            tags=self.tags,
            amount=self.amount,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_cycle(code: str, label: str) -> SchemaCycle:
    """Starts a schema cycle in status draft."""
    return SchemaCycle(code=code, label=label, tags=[], amount=0.0, rate=0.0, status=SchemaCycleStatus.DRAFT)


class SchemaCycleRule(Protocol):
    """A rule a schema cycle must pass. Check returns its problems, or none."""

    def check(self, item: SchemaCycle) -> list[str]: ...


@dataclass
class SchemaCycleRequiredCodeRule:
    message: str

    def check(self, item: SchemaCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaCycleRateRangeRule:
    min: float
    max: float

    def check(self, item: SchemaCycle) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaCycleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SchemaCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class SchemaCycleLabelLengthRule:
    max_length: int

    def check(self, item: SchemaCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaCycleAmountRangeRule:
    min: float
    max: float

    def check(self, item: SchemaCycle) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaCycleValidator:
    """Runs every rule of a schema cycle."""

    rules: list[SchemaCycleRule]

    def validate(self, item: SchemaCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_cycle_validator() -> SchemaCycleValidator:
    return SchemaCycleValidator(
        rules=[SchemaCycleRequiredCodeRule(message="schema cycle needs this field"), SchemaCycleRateRangeRule(min=2.3, max=4778.8), SchemaCycleAllowedLabelRule(allowed=["legacy"]), SchemaCycleLabelLengthRule(max_length=1000), SchemaCycleAmountRangeRule(min=9.4, max=610.4)],
    )


class SchemaCycleStore(Protocol):
    """Keeps schema cycles by code."""

    def find(self, code: str) -> SchemaCycle | None: ...

    def save(self, item: SchemaCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaCycle]: ...


@dataclass
class MemorySchemaCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaCycle]
    order: list[str]

    def find(self, code: str) -> SchemaCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaCycle) -> None:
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

    def list(self) -> list[SchemaCycle]:
        out: list[SchemaCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_cycle_store() -> SchemaCycleStore:
    return MemorySchemaCycleStore(items={}, order=[])


@dataclass
class CachedSchemaCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaCycleStore
    entries: dict[str, SchemaCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaCycle]:
        return self.inner.list()


def new_cached_schema_cycle_store(inner: MemorySchemaCycleStore, ttl: int, clock: Clock) -> SchemaCycleStore:
    return CachedSchemaCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaCycleQuery:
    """Selects schema cycles. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaCycle]) -> list[SchemaCycle]:
        matched: list[SchemaCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_cycles(store: SchemaCycleStore, query: SchemaCycleQuery) -> list[SchemaCycle]:
    return query.apply(store.list())


class SchemaCycleModifier(Protocol):
    """One step of the schema cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaCycle, value: float) -> float: ...


@dataclass
class MinimumSchemaCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSchemaCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelSchemaCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SchemaCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaCycleEngine:
    """Runs the schema cycle steps in order and keeps a trace of each."""

    steps: list[SchemaCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SchemaCycle) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[SchemaCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schema_cycle_engine() -> SchemaCycleEngine:
    return SchemaCycleEngine(
        steps=[MinimumSchemaCycleAdjuster(minimum=40.6), CapSchemaCycleAdjuster(cap=44324.0), LabelSchemaCycleAdjuster(factors={"retail": 1.13, "central": 1.27, "south": 0.97})],
        trace=[],
        floor=0.2,
        ceiling=64641.4,
    )


@dataclass
class SchemaCycleCoordinator:
    """Moves schema cycles through their life cycle and keeps a journal of what it did."""

    store: SchemaCycleStore
    validator: SchemaCycleValidator
    clock: Clock
    journal: list[str]
    engine: SchemaCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaCycleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaCycleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema cycle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_schema_cycle_coordinator(store: SchemaCycleStore, clock: Clock) -> SchemaCycleCoordinator:
    return SchemaCycleCoordinator(
        store=store,
        validator=default_schema_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_cycle_engine(),
    )


def classify_schema_cycle(score: float) -> str:
    """Names the band a schema cycle score falls in."""
    if score < 29.9:
        return "minimal"
    if score < 40.8:
        return "high"
    if score < 46.9:
        return "ok"
    if score < 99.2:
        return "critical"
    return "medium"


def merge_schema_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_schema_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_dead_letter_allocations_for_cycle(items: list[GlobalDeadLetterAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_schema_cycles_from_allocation(items: list[GlobalDeadLetterAllocation]) -> list[SchemaCycle]:
    out: list[SchemaCycle] = []
    for item in items:
        derived = new_schema_cycle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_schema_cycle(item: SchemaCycle) -> str:
    return normalize_dead_letter_preference_code(item.code)
