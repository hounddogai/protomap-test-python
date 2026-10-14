"""Global rollback batches: the record, its validation rules, stores, calculation, workflow, and policies."""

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


class GlobalRollbackBatchStatus(StrEnum):
    """Where a global rollback batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalRollbackBatch:
    """A global rollback batch as the rollback team keeps it."""

    code: str
    name: str
    feature_name: str
    sample_rate: float
    starts_at: int
    status: GlobalRollbackBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRollbackBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalRollbackBatchStatus) -> bool:
        match self.status:
            case GlobalRollbackBatchStatus.OPEN:
                return next_ == GlobalRollbackBatchStatus.RESOLVED
            case GlobalRollbackBatchStatus.IN_REVIEW:
                return next_ == GlobalRollbackBatchStatus.REOPENED or next_ == GlobalRollbackBatchStatus.ARCHIVED
            case GlobalRollbackBatchStatus.RESOLVED:
                return next_ == GlobalRollbackBatchStatus.REOPENED or next_ == GlobalRollbackBatchStatus.ARCHIVED
            case GlobalRollbackBatchStatus.REOPENED:
                match next_:
                    case GlobalRollbackBatchStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRollbackBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rollback batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.sample_rate + float(self.starts_at), 2)

    def copy(self) -> GlobalRollbackBatch:
        return GlobalRollbackBatch(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_rollback_batch(code: str, name: str) -> GlobalRollbackBatch:
    """Starts a global rollback batch in status open."""
    return GlobalRollbackBatch(
        code=code,
        name=name,
        feature_name="",
        sample_rate=0.0,
        starts_at=0,
        status=GlobalRollbackBatchStatus.OPEN,
    )


class GlobalRollbackBatchRule(Protocol):
    """A rule a global rollback batch must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRollbackBatch) -> list[str]: ...


@dataclass
class GlobalRollbackBatchNameLengthRule:
    max_length: int

    def check(self, item: GlobalRollbackBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRollbackBatchSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalRollbackBatch) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalRollbackBatchRequiredCodeRule:
    message: str

    def check(self, item: GlobalRollbackBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRollbackBatchValidator:
    """Runs every rule of a global rollback batch."""

    rules: list[GlobalRollbackBatchRule]

    def validate(self, item: GlobalRollbackBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRollbackBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRollbackBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rollback_batch_validator() -> GlobalRollbackBatchValidator:
    return GlobalRollbackBatchValidator(
        rules=[GlobalRollbackBatchNameLengthRule(max_length=1000), GlobalRollbackBatchSampleRateRangeRule(min=0.6, max=3134.8), GlobalRollbackBatchRequiredCodeRule(message="global rollback batch needs a value")],
    )


class GlobalRollbackBatchStore(Protocol):
    """Keeps global rollback batches by code."""

    def find(self, code: str) -> GlobalRollbackBatch | None: ...

    def save(self, item: GlobalRollbackBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRollbackBatch]: ...


@dataclass
class MemoryGlobalRollbackBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRollbackBatch]
    order: list[str]

    def find(self, code: str) -> GlobalRollbackBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRollbackBatch) -> None:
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

    def list(self) -> list[GlobalRollbackBatch]:
        out: list[GlobalRollbackBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rollback_batch_store() -> GlobalRollbackBatchStore:
    return MemoryGlobalRollbackBatchStore(items={}, order=[])


@dataclass
class CachedGlobalRollbackBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRollbackBatchStore
    entries: dict[str, GlobalRollbackBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRollbackBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRollbackBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRollbackBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRollbackBatch]:
        return self.inner.list()


def new_cached_global_rollback_batch_store(
    inner: MemoryGlobalRollbackBatchStore,
    ttl: int,
    clock: Clock,
) -> GlobalRollbackBatchStore:
    return CachedGlobalRollbackBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRollbackBatchQuery:
    """Selects global rollback batches. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRollbackBatch) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRollbackBatch]) -> list[GlobalRollbackBatch]:
        matched: list[GlobalRollbackBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rollback_batches(
    store: GlobalRollbackBatchStore,
    query: GlobalRollbackBatchQuery,
) -> list[GlobalRollbackBatch]:
    return query.apply(store.list())


class GlobalRollbackBatchModifier(Protocol):
    """One step of the global rollback batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRollbackBatch, value: float) -> float: ...


@dataclass
class CapGlobalRollbackBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalRollbackBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalRollbackBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalRollbackBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameGlobalRollbackBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalRollbackBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalRollbackBatchEngine:
    """Runs the global rollback batch steps in order and keeps a trace of each."""

    steps: list[GlobalRollbackBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalRollbackBatch) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[GlobalRollbackBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_rollback_batch_engine() -> GlobalRollbackBatchEngine:
    return GlobalRollbackBatchEngine(
        steps=[CapGlobalRollbackBatchAdjuster(cap=48638.0), TieredGlobalRollbackBatchAdjuster(bounds=[395.0, 2403.0, 2529.0], rates=[0.89, 1.18, 0.89]), NameGlobalRollbackBatchAdjuster(factors={"east": 1.1, "retail": 0.93})],
        trace=[],
        floor=2.5,
        ceiling=63666.1,
    )


@dataclass
class GlobalRollbackBatchCoordinator:
    """Moves global rollback batches through their life cycle and keeps a journal of what it did."""

    store: GlobalRollbackBatchStore
    validator: GlobalRollbackBatchValidator
    clock: Clock
    journal: list[str]
    engine: GlobalRollbackBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rollback batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRollbackBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rollback batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRollbackBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rollback batch {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_rollback_batch_coordinator(
    store: GlobalRollbackBatchStore,
    clock: Clock,
) -> GlobalRollbackBatchCoordinator:
    return GlobalRollbackBatchCoordinator(
        store=store,
        validator=default_global_rollback_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_global_rollback_batch_engine(),
    )


def probe_global_rollback_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-rollback-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def global_rollback_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_global_rollback_batch_code(code: str) -> str:
    """Puts a global rollback batch code in its canonical GRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRB-"):
        return clean
    return f"GRB-{clean.replace(' ', '-')}"


def global_rollback_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
