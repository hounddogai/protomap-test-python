"""Tiered query cost batches: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class TieredQueryCostBatchStatus(StrEnum):
    """Where a tiered query cost batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredQueryCostBatch:
    """A tiered query cost batch as the query cost team keeps it."""

    code: str
    name: str
    pinned: bool
    sample_rate: float
    grace_days: int
    locale: str
    notes: str
    status: TieredQueryCostBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryCostBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryCostBatchStatus) -> bool:
        match self.status:
            case TieredQueryCostBatchStatus.REQUESTED:
                match next_:
                    case TieredQueryCostBatchStatus.GRANTED | TieredQueryCostBatchStatus.REVOKED:
                        return True
                return False
            case TieredQueryCostBatchStatus.GRANTED:
                return next_ == TieredQueryCostBatchStatus.EXPIRED
            case TieredQueryCostBatchStatus.REVOKED:
                match next_:
                    case TieredQueryCostBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredQueryCostBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query cost batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered query cost batch'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) - self.sample_rate, 2)

    def copy(self) -> TieredQueryCostBatch:
        return TieredQueryCostBatch(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            grace_days=self.grace_days,
            locale=self.locale,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_query_cost_batch(code: str, name: str) -> TieredQueryCostBatch:
    """Starts a tiered query cost batch in status requested."""
    return TieredQueryCostBatch(
        code=code,
        name=name,
        pinned=False,
        sample_rate=0.0,
        grace_days=0,
        locale="",
        notes="",
        status=TieredQueryCostBatchStatus.REQUESTED,
    )


class TieredQueryCostBatchRule(Protocol):
    """A rule a tiered query cost batch must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryCostBatch) -> list[str]: ...


@dataclass
class TieredQueryCostBatchNotesLengthRule:
    max_length: int

    def check(self, item: TieredQueryCostBatch) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryCostBatchRequiredNameRule:
    message: str

    def check(self, item: TieredQueryCostBatch) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryCostBatchCodeLengthRule:
    max_length: int

    def check(self, item: TieredQueryCostBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryCostBatchValidator:
    """Runs every rule of a tiered query cost batch."""

    rules: list[TieredQueryCostBatchRule]

    def validate(self, item: TieredQueryCostBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredQueryCostBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryCostBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_cost_batch_validator() -> TieredQueryCostBatchValidator:
    return TieredQueryCostBatchValidator(
        rules=[TieredQueryCostBatchNotesLengthRule(max_length=32), TieredQueryCostBatchRequiredNameRule(message="tiered query cost batch needs an entry"), TieredQueryCostBatchCodeLengthRule(max_length=86400)],
    )


class TieredQueryCostBatchStore(Protocol):
    """Keeps tiered query cost batches by code."""

    def find(self, code: str) -> TieredQueryCostBatch | None: ...

    def save(self, item: TieredQueryCostBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQueryCostBatch]: ...


@dataclass
class MemoryTieredQueryCostBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQueryCostBatch]
    order: list[str]

    def find(self, code: str) -> TieredQueryCostBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQueryCostBatch) -> None:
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

    def list(self) -> list[TieredQueryCostBatch]:
        out: list[TieredQueryCostBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_query_cost_batch_store() -> TieredQueryCostBatchStore:
    return MemoryTieredQueryCostBatchStore(items={}, order=[])


@dataclass
class CachedTieredQueryCostBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQueryCostBatchStore
    entries: dict[str, TieredQueryCostBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQueryCostBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQueryCostBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQueryCostBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQueryCostBatch]:
        return self.inner.list()


def new_cached_tiered_query_cost_batch_store(
    inner: MemoryTieredQueryCostBatchStore,
    ttl: int,
    clock: Clock,
) -> TieredQueryCostBatchStore:
    return CachedTieredQueryCostBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQueryCostBatchQuery:
    """Selects tiered query cost batches. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQueryCostBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQueryCostBatch]) -> list[TieredQueryCostBatch]:
        matched: list[TieredQueryCostBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_query_cost_batches(
    store: TieredQueryCostBatchStore,
    query: TieredQueryCostBatchQuery,
) -> list[TieredQueryCostBatch]:
    return query.apply(store.list())


@dataclass
class TieredQueryCostBatchCoordinator:
    """Moves tiered query cost batches through their life cycle and keeps a journal of what it did."""

    store: TieredQueryCostBatchStore
    validator: TieredQueryCostBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredQueryCostBatchStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredQueryCostBatchStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_tiered_query_cost_batch_coordinator(
    store: TieredQueryCostBatchStore,
    clock: Clock,
) -> TieredQueryCostBatchCoordinator:
    return TieredQueryCostBatchCoordinator(
        store=store,
        validator=default_tiered_query_cost_batch_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_query_cost_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_query_cost_batch_code(code: str) -> str:
    """Puts a tiered query cost batch code in its canonical TQCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQCB-"):
        return clean
    return f"TQCB-{clean.replace(' ', '-')}"
