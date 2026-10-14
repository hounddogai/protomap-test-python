"""Fallback query cost batches: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.credit_group.default_warehouse_credit_forecast import (
    DefaultWarehouseCreditForecast,
)
from acme_data.domains.costops.warehouse_credit.credit_group.legacy_warehouse_credit_group import (
    normalize_legacy_warehouse_credit_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class FallbackQueryCostBatchStatus(StrEnum):
    """Where a fallback query cost batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackQueryCostBatch:
    """The record of a fallback query cost batch and its current status."""

    code: str
    name: str
    approved: bool
    created_at: int
    phone: str
    ceiling: float
    expires_at: int
    limit: int
    accuracy: float
    floor_value: float
    status: FallbackQueryCostBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryCostBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryCostBatchStatus) -> bool:
        match self.status:
            case FallbackQueryCostBatchStatus.CREATED:
                return next_ == FallbackQueryCostBatchStatus.RETIRED
            case FallbackQueryCostBatchStatus.VALIDATED:
                match next_:
                    case FallbackQueryCostBatchStatus.PUBLISHED | FallbackQueryCostBatchStatus.RETIRED:
                        return True
                return False
            case FallbackQueryCostBatchStatus.PUBLISHED:
                match next_:
                    case FallbackQueryCostBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryCostBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query cost batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(self.floor_value - self.accuracy, 2)

    def copy(self) -> FallbackQueryCostBatch:
        return FallbackQueryCostBatch(
            code=self.code,
            name=self.name,
            approved=self.approved,
            created_at=self.created_at,
            phone=self.phone,
            ceiling=self.ceiling,
            expires_at=self.expires_at,
            limit=self.limit,
            accuracy=self.accuracy,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_query_cost_batch(code: str, name: str) -> FallbackQueryCostBatch:
    """Starts a fallback query cost batch in status created."""
    return FallbackQueryCostBatch(
        code=code,
        name=name,
        approved=False,
        created_at=0,
        phone="",
        ceiling=0.0,
        expires_at=0,
        limit=0,
        accuracy=0.0,
        floor_value=0.0,
        status=FallbackQueryCostBatchStatus.CREATED,
    )


class FallbackQueryCostBatchRule(Protocol):
    """A rule a fallback query cost batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryCostBatch) -> list[str]: ...


@dataclass
class FallbackQueryCostBatchRequiredPhoneRule:
    message: str

    def check(self, item: FallbackQueryCostBatch) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostBatchNameLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackQueryCostBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class FallbackQueryCostBatchCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FallbackQueryCostBatch) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class FallbackQueryCostBatchRequiredNameRule:
    message: str

    def check(self, item: FallbackQueryCostBatch) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostBatchCodePrefixRule:
    prefix: str

    def check(self, item: FallbackQueryCostBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackQueryCostBatchValidator:
    """Runs every rule of a fallback query cost batch."""

    rules: list[FallbackQueryCostBatchRule]

    def validate(self, item: FallbackQueryCostBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackQueryCostBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryCostBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_cost_batch_validator() -> FallbackQueryCostBatchValidator:
    return FallbackQueryCostBatchValidator(
        rules=[FallbackQueryCostBatchRequiredPhoneRule(message="fallback query cost batch needs a value"), FallbackQueryCostBatchNameLengthRule(max_length=64), FallbackQueryCostBatchAllowedCodeRule(allowed=["default"]), FallbackQueryCostBatchCeilingRangeRule(min=2.1, max=2687.9), FallbackQueryCostBatchRequiredNameRule(message="fallback query cost batch needs a value"), FallbackQueryCostBatchCodePrefixRule(prefix="X")],
    )


class FallbackQueryCostBatchStore(Protocol):
    """Keeps fallback query cost batches by code."""

    def find(self, code: str) -> FallbackQueryCostBatch | None: ...

    def save(self, item: FallbackQueryCostBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryCostBatch]: ...


@dataclass
class MemoryFallbackQueryCostBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryCostBatch]
    order: list[str]

    def find(self, code: str) -> FallbackQueryCostBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryCostBatch) -> None:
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

    def list(self) -> list[FallbackQueryCostBatch]:
        out: list[FallbackQueryCostBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_cost_batch_store() -> FallbackQueryCostBatchStore:
    return MemoryFallbackQueryCostBatchStore(items={}, order=[])


@dataclass
class CachedFallbackQueryCostBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryCostBatchStore
    entries: dict[str, FallbackQueryCostBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryCostBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryCostBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryCostBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryCostBatch]:
        return self.inner.list()


def new_cached_fallback_query_cost_batch_store(
    inner: MemoryFallbackQueryCostBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryCostBatchStore:
    return CachedFallbackQueryCostBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryCostBatchQuery:
    """Selects fallback query cost batches. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryCostBatch) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryCostBatch]) -> list[FallbackQueryCostBatch]:
        matched: list[FallbackQueryCostBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_cost_batches(
    store: FallbackQueryCostBatchStore,
    query: FallbackQueryCostBatchQuery,
) -> list[FallbackQueryCostBatch]:
    return query.apply(store.list())


@dataclass
class FallbackQueryCostBatchManager:
    """Moves fallback query cost batches through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryCostBatchStore
    validator: FallbackQueryCostBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryCostBatchStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryCostBatchStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_fallback_query_cost_batch_manager(
    store: FallbackQueryCostBatchStore,
    clock: Clock,
) -> FallbackQueryCostBatchManager:
    return FallbackQueryCostBatchManager(
        store=store,
        validator=default_fallback_query_cost_batch_validator(),
        clock=clock,
        journal=[],
    )


def fallback_query_cost_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_query_cost_batch_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_fallback_query_cost_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_warehouse_credit_forecasts_for_batch(
    items: list[DefaultWarehouseCreditForecast],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_fallback_query_cost_batches_from_forecast(
    items: list[DefaultWarehouseCreditForecast],
) -> list[FallbackQueryCostBatch]:
    out: list[FallbackQueryCostBatch] = []
    for item in items:
        derived = new_fallback_query_cost_batch(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_fallback_query_cost_batch(item: FallbackQueryCostBatch) -> str:
    return normalize_legacy_warehouse_credit_group_code(item.code)
