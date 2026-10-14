"""Global cursor exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalCursorExceptionStatus(StrEnum):
    """Where a global cursor exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalCursorException:
    """A global cursor exception as the cursor team keeps it."""

    code: str
    name: str
    rate: float
    ends_at: int
    batch_size: int
    revision: int
    null_ratio: float
    sample_rate: float
    label: str
    category: str
    duration_minutes: int
    status: GlobalCursorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCursorExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalCursorExceptionStatus) -> bool:
        match self.status:
            case GlobalCursorExceptionStatus.DRAFT:
                match next_:
                    case GlobalCursorExceptionStatus.SUSPENDED | GlobalCursorExceptionStatus.CLOSED:
                        return True
                return False
            case GlobalCursorExceptionStatus.PENDING:
                return next_ == GlobalCursorExceptionStatus.CLOSED
            case GlobalCursorExceptionStatus.ACTIVE:
                return next_ == GlobalCursorExceptionStatus.SUSPENDED
            case GlobalCursorExceptionStatus.SUSPENDED:
                return next_ == GlobalCursorExceptionStatus.CLOSED
        return False

    def move_to(self, next_: GlobalCursorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cursor exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.revision) - float(self.batch_size), 2)

    def copy(self) -> GlobalCursorException:
        return GlobalCursorException(
            code=self.code,
            name=self.name,
            rate=self.rate,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            revision=self.revision,
            null_ratio=self.null_ratio,
            sample_rate=self.sample_rate,
            label=self.label,
            category=self.category,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_cursor_exception(code: str, name: str) -> GlobalCursorException:
    """Starts a global cursor exception in status draft."""
    return GlobalCursorException(
        code=code,
        name=name,
        rate=0.0,
        ends_at=0,
        batch_size=0,
        revision=0,
        null_ratio=0.0,
        sample_rate=0.0,
        label="",
        category="",
        duration_minutes=0,
        status=GlobalCursorExceptionStatus.DRAFT,
    )


class GlobalCursorExceptionRule(Protocol):
    """A rule a global cursor exception must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCursorException) -> list[str]: ...


@dataclass
class GlobalCursorExceptionRequiredNameRule:
    message: str

    def check(self, item: GlobalCursorException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCursorExceptionRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCursorException) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCursorExceptionCategoryLengthRule:
    max_length: int

    def check(self, item: GlobalCursorException) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCursorExceptionValidator:
    """Runs every rule of a global cursor exception."""

    rules: list[GlobalCursorExceptionRule]

    def validate(self, item: GlobalCursorException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCursorException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCursorException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cursor_exception_validator() -> GlobalCursorExceptionValidator:
    return GlobalCursorExceptionValidator(
        rules=[GlobalCursorExceptionRequiredNameRule(message="global cursor exception needs an entry"), GlobalCursorExceptionRateRangeRule(min=5.1, max=1113.1), GlobalCursorExceptionCategoryLengthRule(max_length=1000)],
    )


class GlobalCursorExceptionStore(Protocol):
    """Keeps global cursor exceptions by code."""

    def find(self, code: str) -> GlobalCursorException | None: ...

    def save(self, item: GlobalCursorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCursorException]: ...


@dataclass
class MemoryGlobalCursorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCursorException]
    order: list[str]

    def find(self, code: str) -> GlobalCursorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCursorException) -> None:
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

    def list(self) -> list[GlobalCursorException]:
        out: list[GlobalCursorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cursor_exception_store() -> GlobalCursorExceptionStore:
    return MemoryGlobalCursorExceptionStore(items={}, order=[])


@dataclass
class CachedGlobalCursorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCursorExceptionStore
    entries: dict[str, GlobalCursorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCursorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCursorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCursorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCursorException]:
        return self.inner.list()


def new_cached_global_cursor_exception_store(
    inner: MemoryGlobalCursorExceptionStore,
    ttl: int,
    clock: Clock,
) -> GlobalCursorExceptionStore:
    return CachedGlobalCursorExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCursorExceptionQuery:
    """Selects global cursor exceptions. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCursorException) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCursorException]) -> list[GlobalCursorException]:
        matched: list[GlobalCursorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cursor_exceptions(
    store: GlobalCursorExceptionStore,
    query: GlobalCursorExceptionQuery,
) -> list[GlobalCursorException]:
    return query.apply(store.list())


class GlobalCursorExceptionStep(Protocol):
    """One step of the global cursor exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCursorException, value: float) -> float: ...


@dataclass
class GlobalCursorExceptionEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: GlobalCursorException, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RoundingGlobalCursorExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCursorException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalCursorExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCursorException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalCursorExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCursorException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalCursorExceptionEngine:
    """Runs the global cursor exception steps in order and keeps a trace of each."""

    steps: list[GlobalCursorExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalCursorException) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[GlobalCursorException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_cursor_exception_engine() -> GlobalCursorExceptionEngine:
    return GlobalCursorExceptionEngine(
        steps=[GlobalCursorExceptionEndsAtOffsetAdjuster(weight=1.7), RoundingGlobalCursorExceptionAdjuster(step=0.25), CapGlobalCursorExceptionAdjuster(cap=27105.0), TieredGlobalCursorExceptionAdjuster(bounds=[1694.0, 2088.0, 5806.0], rates=[0.95, 1.04, 0.8])],
        trace=[],
        floor=2.2,
        ceiling=18447.1,
    )


@dataclass
class GlobalCursorExceptionService:
    """Moves global cursor exceptions through their life cycle and keeps a journal of what it did."""

    store: GlobalCursorExceptionStore
    validator: GlobalCursorExceptionValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCursorExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCursorExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCursorExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor exception {code} not found")
        result = self.engine.price(item)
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


def new_global_cursor_exception_service(
    store: GlobalCursorExceptionStore,
    clock: Clock,
) -> GlobalCursorExceptionService:
    return GlobalCursorExceptionService(
        store=store,
        validator=default_global_cursor_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_global_cursor_exception_engine(),
    )


def global_cursor_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def global_cursor_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_cursor_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-cursor-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
