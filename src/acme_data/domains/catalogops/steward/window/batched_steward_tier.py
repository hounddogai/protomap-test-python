"""Batched steward tiers: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class BatchedStewardTierStatus(StrEnum):
    """Where a batched steward tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedStewardTier:
    """A batched steward tier as the steward team keeps it."""

    code: str
    name: str
    category: str
    feature_name: str
    unit: str
    amount: float
    status: BatchedStewardTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStewardTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedStewardTierStatus) -> bool:
        match self.status:
            case BatchedStewardTierStatus.DRAFT:
                return next_ == BatchedStewardTierStatus.PENDING
            case BatchedStewardTierStatus.PENDING:
                return next_ == BatchedStewardTierStatus.SUSPENDED
            case BatchedStewardTierStatus.ACTIVE:
                return next_ == BatchedStewardTierStatus.CLOSED
            case BatchedStewardTierStatus.SUSPENDED:
                match next_:
                    case BatchedStewardTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedStewardTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched steward tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> BatchedStewardTier:
        return BatchedStewardTier(
            code=self.code,
            name=self.name,
            category=self.category,
            feature_name=self.feature_name,
            unit=self.unit,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_steward_tier(code: str, name: str) -> BatchedStewardTier:
    """Starts a batched steward tier in status draft."""
    return BatchedStewardTier(
        code=code,
        name=name,
        category="",
        feature_name="",
        unit="",
        amount=0.0,
        status=BatchedStewardTierStatus.DRAFT,
    )


class BatchedStewardTierRule(Protocol):
    """A rule a batched steward tier must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStewardTier) -> list[str]: ...


@dataclass
class BatchedStewardTierCodePrefixRule:
    prefix: str

    def check(self, item: BatchedStewardTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedStewardTierCodeLengthRule:
    max_length: int

    def check(self, item: BatchedStewardTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardTierRequiredCategoryRule:
    message: str

    def check(self, item: BatchedStewardTier) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStewardTierAmountRangeRule:
    min: float
    max: float

    def check(self, item: BatchedStewardTier) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedStewardTierFeatureNameLengthRule:
    max_length: int

    def check(self, item: BatchedStewardTier) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardTierValidator:
    """Runs every rule of a batched steward tier."""

    rules: list[BatchedStewardTierRule]

    def validate(self, item: BatchedStewardTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedStewardTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStewardTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_steward_tier_validator() -> BatchedStewardTierValidator:
    return BatchedStewardTierValidator(
        rules=[BatchedStewardTierCodePrefixRule(prefix="REF"), BatchedStewardTierCodeLengthRule(max_length=120), BatchedStewardTierRequiredCategoryRule(message="batched steward tier needs a value"), BatchedStewardTierAmountRangeRule(min=7.8, max=1029.0), BatchedStewardTierFeatureNameLengthRule(max_length=255)],
    )


class BatchedStewardTierStore(Protocol):
    """Keeps batched steward tiers by code."""

    def find(self, code: str) -> BatchedStewardTier | None: ...

    def save(self, item: BatchedStewardTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedStewardTier]: ...


@dataclass
class MemoryBatchedStewardTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedStewardTier]
    order: list[str]

    def find(self, code: str) -> BatchedStewardTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedStewardTier) -> None:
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

    def list(self) -> list[BatchedStewardTier]:
        out: list[BatchedStewardTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_steward_tier_store() -> BatchedStewardTierStore:
    return MemoryBatchedStewardTierStore(items={}, order=[])


@dataclass
class CachedBatchedStewardTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedStewardTierStore
    entries: dict[str, BatchedStewardTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedStewardTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedStewardTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedStewardTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedStewardTier]:
        return self.inner.list()


def new_cached_batched_steward_tier_store(
    inner: MemoryBatchedStewardTierStore,
    ttl: int,
    clock: Clock,
) -> BatchedStewardTierStore:
    return CachedBatchedStewardTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedStewardTierQuery:
    """Selects batched steward tiers. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedStewardTier) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedStewardTier]) -> list[BatchedStewardTier]:
        matched: list[BatchedStewardTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_steward_tiers(
    store: BatchedStewardTierStore,
    query: BatchedStewardTierQuery,
) -> list[BatchedStewardTier]:
    return query.apply(store.list())


@dataclass
class BatchedStewardTierWorkflow:
    """Moves batched steward tiers through their life cycle and keeps a journal of what it did."""

    store: BatchedStewardTierStore
    validator: BatchedStewardTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedStewardTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedStewardTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_batched_steward_tier_workflow(store: BatchedStewardTierStore, clock: Clock) -> BatchedStewardTierWorkflow:
    return BatchedStewardTierWorkflow(
        store=store,
        validator=default_batched_steward_tier_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_steward_tier_code(code: str) -> str:
    """Puts a batched steward tier code in its canonical BST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BST-"):
        return clean
    return f"BST-{clean.replace(' ', '-')}"


def batched_steward_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def batched_steward_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def batched_steward_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
