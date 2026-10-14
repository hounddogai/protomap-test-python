"""Variant agreements: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class VariantAgreementStatus(StrEnum):
    """Where a variant agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class VariantAgreement:
    """A variant agreement. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    batch_size: int
    sequence: int
    reviewer: str
    schema_version: int
    status: VariantAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: VariantAgreementStatus) -> bool:
        match self.status:
            case VariantAgreementStatus.NEW:
                match next_:
                    case VariantAgreementStatus.QUEUED:
                        return True
                return False
            case VariantAgreementStatus.QUEUED:
                match next_:
                    case VariantAgreementStatus.RUNNING:
                        return True
                return False
            case VariantAgreementStatus.RUNNING:
                return next_ == VariantAgreementStatus.DONE or next_ == VariantAgreementStatus.FAILED
            case VariantAgreementStatus.DONE:
                return next_ == VariantAgreementStatus.FAILED
        return False

    def move_to(self, next_: VariantAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'variant agreement'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.schema_version) * self.discount, 2)

    def copy(self) -> VariantAgreement:
        return VariantAgreement(
            code=self.code,
            name=self.name,
            discount=self.discount,
            batch_size=self.batch_size,
            sequence=self.sequence,
            reviewer=self.reviewer,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_variant_agreement(code: str, name: str) -> VariantAgreement:
    """Starts a variant agreement in status new."""
    return VariantAgreement(
        code=code,
        name=name,
        discount=0.0,
        batch_size=0,
        sequence=0,
        reviewer="",
        schema_version=0,
        status=VariantAgreementStatus.NEW,
    )


class VariantAgreementStore(Protocol):
    """Keeps variant agreements by code."""

    def find(self, code: str) -> VariantAgreement | None: ...

    def save(self, item: VariantAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantAgreement]: ...


@dataclass
class MemoryVariantAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantAgreement]
    order: list[str]

    def find(self, code: str) -> VariantAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantAgreement) -> None:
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

    def list(self) -> list[VariantAgreement]:
        out: list[VariantAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_agreement_store() -> VariantAgreementStore:
    return MemoryVariantAgreementStore(items={}, order=[])


@dataclass
class CachedVariantAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantAgreementStore
    entries: dict[str, VariantAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantAgreement]:
        return self.inner.list()


def new_cached_variant_agreement_store(
    inner: MemoryVariantAgreementStore,
    ttl: int,
    clock: Clock,
) -> VariantAgreementStore:
    return CachedVariantAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantAgreementQuery:
    """Selects variant agreements. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantAgreement]) -> list[VariantAgreement]:
        matched: list[VariantAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_agreements(store: VariantAgreementStore, query: VariantAgreementQuery) -> list[VariantAgreement]:
    return query.apply(store.list())


def merge_variant_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_variant_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
