"""Fallback dimension bundles: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.cycle.weighted_cache_entry_allocation import (
    WeightedCacheEntryAllocation,
    weighted_cache_entry_allocation_bucket,
)
from acme_data.domains.semantic.view.view_checkpoint.pending_view_checkpoint import pending_view_checkpoint_weight
from acme_data.domains.semantic.view.view_checkpoint.view_mapping import ViewMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class FallbackDimensionBundleStatus(StrEnum):
    """Where a fallback dimension bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackDimensionBundle:
    """One fallback dimension bundle, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    threshold: float
    checksum: str
    sequence: int
    job_id: str
    segment: str
    updated_at: int
    status: FallbackDimensionBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDimensionBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackDimensionBundleStatus) -> bool:
        match self.status:
            case FallbackDimensionBundleStatus.CREATED:
                match next_:
                    case FallbackDimensionBundleStatus.RETIRED:
                        return True
                return False
            case FallbackDimensionBundleStatus.VALIDATED:
                match next_:
                    case FallbackDimensionBundleStatus.PUBLISHED | FallbackDimensionBundleStatus.RETIRED:
                        return True
                return False
            case FallbackDimensionBundleStatus.PUBLISHED:
                return next_ == FallbackDimensionBundleStatus.RETIRED
        return False

    def move_to(self, next_: FallbackDimensionBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dimension bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(self.threshold - float(self.updated_at), 2)

    def copy(self) -> FallbackDimensionBundle:
        return FallbackDimensionBundle(
            code=self.code,
            label=self.label,
            active=self.active,
            threshold=self.threshold,
            checksum=self.checksum,
            sequence=self.sequence,
            job_id=self.job_id,
            segment=self.segment,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_dimension_bundle(code: str, label: str) -> FallbackDimensionBundle:
    """Starts a fallback dimension bundle in status created."""
    return FallbackDimensionBundle(
        code=code,
        label=label,
        active=False,
        threshold=0.0,
        checksum="",
        sequence=0,
        job_id="",
        segment="",
        updated_at=0,
        status=FallbackDimensionBundleStatus.CREATED,
    )


class FallbackDimensionBundleRule(Protocol):
    """A rule a fallback dimension bundle must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDimensionBundle) -> list[str]: ...


@dataclass
class FallbackDimensionBundleActiveGuardRule:
    limit: float

    def check(self, item: FallbackDimensionBundle) -> list[str]:
        if item.active and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackDimensionBundleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackDimensionBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackDimensionBundleAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: FallbackDimensionBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is not allowed"]
        return []


@dataclass
class FallbackDimensionBundleChecksumLengthRule:
    max_length: int

    def check(self, item: FallbackDimensionBundle) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDimensionBundleValidator:
    """Runs every rule of a fallback dimension bundle."""

    rules: list[FallbackDimensionBundleRule]

    def validate(self, item: FallbackDimensionBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDimensionBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDimensionBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dimension_bundle_validator() -> FallbackDimensionBundleValidator:
    return FallbackDimensionBundleValidator(
        rules=[FallbackDimensionBundleActiveGuardRule(limit=6.4), FallbackDimensionBundleCodePrefixRule(prefix="Q"), FallbackDimensionBundleAllowedChecksumRule(allowed=["rolling"]), FallbackDimensionBundleChecksumLengthRule(max_length=1000)],
    )


class FallbackDimensionBundleStore(Protocol):
    """Keeps fallback dimension bundles by code."""

    def find(self, code: str) -> FallbackDimensionBundle | None: ...

    def save(self, item: FallbackDimensionBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDimensionBundle]: ...


@dataclass
class MemoryFallbackDimensionBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDimensionBundle]
    order: list[str]

    def find(self, code: str) -> FallbackDimensionBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDimensionBundle) -> None:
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

    def list(self) -> list[FallbackDimensionBundle]:
        out: list[FallbackDimensionBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dimension_bundle_store() -> FallbackDimensionBundleStore:
    return MemoryFallbackDimensionBundleStore(items={}, order=[])


@dataclass
class CachedFallbackDimensionBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDimensionBundleStore
    entries: dict[str, FallbackDimensionBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDimensionBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDimensionBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDimensionBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDimensionBundle]:
        return self.inner.list()


def new_cached_fallback_dimension_bundle_store(
    inner: MemoryFallbackDimensionBundleStore,
    ttl: int,
    clock: Clock,
) -> FallbackDimensionBundleStore:
    return CachedFallbackDimensionBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDimensionBundleQuery:
    """Selects fallback dimension bundles. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDimensionBundle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDimensionBundle]) -> list[FallbackDimensionBundle]:
        matched: list[FallbackDimensionBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dimension_bundles(
    store: FallbackDimensionBundleStore,
    query: FallbackDimensionBundleQuery,
) -> list[FallbackDimensionBundle]:
    return query.apply(store.list())


@dataclass
class FallbackDimensionBundleWorkflow:
    """Moves fallback dimension bundles through their life cycle and keeps a journal of what it did."""

    store: FallbackDimensionBundleStore
    validator: FallbackDimensionBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dimension bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDimensionBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dimension bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDimensionBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_dimension_bundle_workflow(
    store: FallbackDimensionBundleStore,
    clock: Clock,
) -> FallbackDimensionBundleWorkflow:
    return FallbackDimensionBundleWorkflow(
        store=store,
        validator=default_fallback_dimension_bundle_validator(),
        clock=clock,
        journal=[],
    )


def fallback_dimension_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_dimension_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_dimension_bundle_code(code: str) -> str:
    """Puts a fallback dimension bundle code in its canonical FDB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDB-"):
        return clean
    return f"FDB-{clean.replace(' ', '-')}"


def summarize_weighted_cache_entry_allocations_for_bundle(
    items: list[WeightedCacheEntryAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_fallback_dimension_bundles_from_allocation(
    items: list[WeightedCacheEntryAllocation],
) -> list[FallbackDimensionBundle]:
    out: list[FallbackDimensionBundle] = []
    for item in items:
        derived = new_fallback_dimension_bundle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_fallback_dimension_bundle(item: FallbackDimensionBundle) -> str:
    return weighted_cache_entry_allocation_bucket(item.adjusted_load())


def summarize_view_mappings_for_bundle(items: list[ViewMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_fallback_dimension_bundles_from_mapping(items: list[ViewMapping]) -> list[FallbackDimensionBundle]:
    out: list[FallbackDimensionBundle] = []
    for item in items:
        derived = new_fallback_dimension_bundle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_fallback_dimension_bundle(item: FallbackDimensionBundle) -> float:
    return pending_view_checkpoint_weight(3, True)
