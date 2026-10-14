"""Batched purpose policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedPurposePolicyStatus(StrEnum):
    """Where a batched purpose policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedPurposePolicy:
    """A batched purpose policy as the purpose team keeps it."""

    code: str
    title: str
    row_count: int
    created_at: int
    archived: bool
    currency: str
    priority: int
    accuracy: float
    active: bool
    status: BatchedPurposePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPurposePolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedPurposePolicyStatus) -> bool:
        match self.status:
            case BatchedPurposePolicyStatus.DRAFT:
                match next_:
                    case BatchedPurposePolicyStatus.PENDING:
                        return True
                return False
            case BatchedPurposePolicyStatus.PENDING:
                return next_ == BatchedPurposePolicyStatus.ACTIVE or next_ == BatchedPurposePolicyStatus.SUSPENDED
            case BatchedPurposePolicyStatus.ACTIVE:
                match next_:
                    case BatchedPurposePolicyStatus.SUSPENDED | BatchedPurposePolicyStatus.CLOSED:
                        return True
                return False
            case BatchedPurposePolicyStatus.SUSPENDED:
                match next_:
                    case BatchedPurposePolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedPurposePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched purpose policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'batched purpose policy'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.created_at) * self.accuracy, 2)

    def copy(self) -> BatchedPurposePolicy:
        return BatchedPurposePolicy(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            created_at=self.created_at,
            archived=self.archived,
            currency=self.currency,
            priority=self.priority,
            accuracy=self.accuracy,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_purpose_policy(code: str, title: str) -> BatchedPurposePolicy:
    """Starts a batched purpose policy in status draft."""
    return BatchedPurposePolicy(
        code=code,
        title=title,
        row_count=0,
        created_at=0,
        archived=False,
        currency="",
        priority=0,
        accuracy=0.0,
        active=False,
        status=BatchedPurposePolicyStatus.DRAFT,
    )


class BatchedPurposePolicyRule(Protocol):
    """A rule a batched purpose policy must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPurposePolicy) -> list[str]: ...


@dataclass
class BatchedPurposePolicyAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedPurposePolicy) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedPurposePolicyCodePrefixRule:
    prefix: str

    def check(self, item: BatchedPurposePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedPurposePolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedPurposePolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class BatchedPurposePolicyCodeLengthRule:
    max_length: int

    def check(self, item: BatchedPurposePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposePolicyPriorityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedPurposePolicy) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedPurposePolicyValidator:
    """Runs every rule of a batched purpose policy."""

    rules: list[BatchedPurposePolicyRule]

    def validate(self, item: BatchedPurposePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPurposePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPurposePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_purpose_policy_validator() -> BatchedPurposePolicyValidator:
    return BatchedPurposePolicyValidator(
        rules=[BatchedPurposePolicyAccuracyRangeRule(min=6.7, max=1978.4), BatchedPurposePolicyCodePrefixRule(prefix="REF"), BatchedPurposePolicyAllowedCodeRule(allowed=[]), BatchedPurposePolicyCodeLengthRule(max_length=3600), BatchedPurposePolicyPriorityRangeRule(min=64, max=120)],
    )


class BatchedPurposePolicyStore(Protocol):
    """Keeps batched purpose policies by code."""

    def find(self, code: str) -> BatchedPurposePolicy | None: ...

    def save(self, item: BatchedPurposePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPurposePolicy]: ...


@dataclass
class MemoryBatchedPurposePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPurposePolicy]
    order: list[str]

    def find(self, code: str) -> BatchedPurposePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPurposePolicy) -> None:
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

    def list(self) -> list[BatchedPurposePolicy]:
        out: list[BatchedPurposePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_purpose_policy_store() -> BatchedPurposePolicyStore:
    return MemoryBatchedPurposePolicyStore(items={}, order=[])


@dataclass
class CachedBatchedPurposePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPurposePolicyStore
    entries: dict[str, BatchedPurposePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPurposePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPurposePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPurposePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPurposePolicy]:
        return self.inner.list()


def new_cached_batched_purpose_policy_store(
    inner: MemoryBatchedPurposePolicyStore,
    ttl: int,
    clock: Clock,
) -> BatchedPurposePolicyStore:
    return CachedBatchedPurposePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPurposePolicyQuery:
    """Selects batched purpose policies. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPurposePolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPurposePolicy]) -> list[BatchedPurposePolicy]:
        matched: list[BatchedPurposePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_purpose_policies(
    store: BatchedPurposePolicyStore,
    query: BatchedPurposePolicyQuery,
) -> list[BatchedPurposePolicy]:
    return query.apply(store.list())


class BatchedPurposePolicyStep(Protocol):
    """One step of the batched purpose policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedPurposePolicy, value: float) -> float: ...


@dataclass
class MinimumBatchedPurposePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedPurposePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleBatchedPurposePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedPurposePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedPurposePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedPurposePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedPurposePolicyPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: BatchedPurposePolicy, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class BatchedPurposePolicyEngine:
    """Runs the batched purpose policy steps in order and keeps a trace of each."""

    steps: list[BatchedPurposePolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedPurposePolicy) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedPurposePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_purpose_policy_engine() -> BatchedPurposePolicyEngine:
    return BatchedPurposePolicyEngine(
        steps=[MinimumBatchedPurposePolicyAdjuster(minimum=5.0), TitleBatchedPurposePolicyAdjuster(factors={"retail": 1.24, "west": 1.25, "south": 0.9}), RoundingBatchedPurposePolicyAdjuster(step=5.0), BatchedPurposePolicyPriorityOffsetAdjuster(weight=1.43)],
        trace=[],
        floor=2.0,
        ceiling=92620.7,
    )


@dataclass
class BatchedPurposePolicyService:
    """Moves batched purpose policies through their life cycle and keeps a journal of what it did."""

    store: BatchedPurposePolicyStore
    validator: BatchedPurposePolicyValidator
    clock: Clock
    journal: list[str]
    engine: BatchedPurposePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPurposePolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPurposePolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose policy {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_purpose_policy_service(
    store: BatchedPurposePolicyStore,
    clock: Clock,
) -> BatchedPurposePolicyService:
    return BatchedPurposePolicyService(
        store=store,
        validator=default_batched_purpose_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_purpose_policy_engine(),
    )


def normalize_batched_purpose_policy_code(code: str) -> str:
    """Puts a batched purpose policy code in its canonical BPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BPP-"):
        return clean
    return f"BPP-{clean.replace(' ', '-')}"


def batched_purpose_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
