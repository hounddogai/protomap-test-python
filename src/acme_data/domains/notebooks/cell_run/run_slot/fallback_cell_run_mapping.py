"""Fallback cell run mappings: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class FallbackCellRunMappingStatus(StrEnum):
    """Where a fallback cell run mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackCellRunMapping:
    """One fallback cell run mapping, with what the planners need to act on it."""

    code: str
    label: str
    feature_name: str
    version: int
    visible: bool
    contact_email: str
    region: str
    starts_at: int
    retries: int
    locale: str
    status: FallbackCellRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCellRunMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackCellRunMappingStatus) -> bool:
        match self.status:
            case FallbackCellRunMappingStatus.PLANNED:
                return next_ == FallbackCellRunMappingStatus.SCHEDULED
            case FallbackCellRunMappingStatus.SCHEDULED:
                return next_ == FallbackCellRunMappingStatus.IN_PROGRESS
            case FallbackCellRunMappingStatus.IN_PROGRESS:
                return next_ == FallbackCellRunMappingStatus.CANCELLED
            case FallbackCellRunMappingStatus.COMPLETED:
                return next_ == FallbackCellRunMappingStatus.CANCELLED
        return False

    def move_to(self, next_: FallbackCellRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cell run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'fallback cell run mapping'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) - float(self.version), 2)

    def copy(self) -> FallbackCellRunMapping:
        return FallbackCellRunMapping(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            version=self.version,
            visible=self.visible,
            contact_email=self.contact_email,
            region=self.region,
            starts_at=self.starts_at,
            retries=self.retries,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_cell_run_mapping(code: str, label: str) -> FallbackCellRunMapping:
    """Starts a fallback cell run mapping in status planned."""
    return FallbackCellRunMapping(
        code=code,
        label=label,
        feature_name="",
        version=0,
        visible=False,
        contact_email="",
        region="",
        starts_at=0,
        retries=0,
        locale="",
        status=FallbackCellRunMappingStatus.PLANNED,
    )


class FallbackCellRunMappingRule(Protocol):
    """A rule a fallback cell run mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCellRunMapping) -> list[str]: ...


@dataclass
class FallbackCellRunMappingVersionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCellRunMapping) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCellRunMappingVisibleGuardRule:
    limit: int

    def check(self, item: FallbackCellRunMapping) -> list[str]:
        if item.visible and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while visible"]
        return []


@dataclass
class FallbackCellRunMappingRequiredCodeRule:
    message: str

    def check(self, item: FallbackCellRunMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCellRunMappingRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCellRunMapping) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FallbackCellRunMappingLabelLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunMappingRequiredLabelRule:
    message: str

    def check(self, item: FallbackCellRunMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCellRunMappingValidator:
    """Runs every rule of a fallback cell run mapping."""

    rules: list[FallbackCellRunMappingRule]

    def validate(self, item: FallbackCellRunMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackCellRunMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCellRunMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cell_run_mapping_validator() -> FallbackCellRunMappingValidator:
    return FallbackCellRunMappingValidator(
        rules=[FallbackCellRunMappingVersionRangeRule(min=32, max=80), FallbackCellRunMappingVisibleGuardRule(limit=255), FallbackCellRunMappingRequiredCodeRule(message="fallback cell run mapping needs this field"), FallbackCellRunMappingRetriesRangeRule(min=80, max=86400), FallbackCellRunMappingLabelLengthRule(max_length=64), FallbackCellRunMappingRequiredLabelRule(message="fallback cell run mapping needs a value")],
    )


class FallbackCellRunMappingStore(Protocol):
    """Keeps fallback cell run mappings by code."""

    def find(self, code: str) -> FallbackCellRunMapping | None: ...

    def save(self, item: FallbackCellRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCellRunMapping]: ...


@dataclass
class MemoryFallbackCellRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCellRunMapping]
    order: list[str]

    def find(self, code: str) -> FallbackCellRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCellRunMapping) -> None:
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

    def list(self) -> list[FallbackCellRunMapping]:
        out: list[FallbackCellRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cell_run_mapping_store() -> FallbackCellRunMappingStore:
    return MemoryFallbackCellRunMappingStore(items={}, order=[])


@dataclass
class CachedFallbackCellRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCellRunMappingStore
    entries: dict[str, FallbackCellRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCellRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCellRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCellRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCellRunMapping]:
        return self.inner.list()


def new_cached_fallback_cell_run_mapping_store(
    inner: MemoryFallbackCellRunMappingStore,
    ttl: int,
    clock: Clock,
) -> FallbackCellRunMappingStore:
    return CachedFallbackCellRunMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCellRunMappingQuery:
    """Selects fallback cell run mappings. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCellRunMapping) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCellRunMapping]) -> list[FallbackCellRunMapping]:
        matched: list[FallbackCellRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cell_run_mappings(
    store: FallbackCellRunMappingStore,
    query: FallbackCellRunMappingQuery,
) -> list[FallbackCellRunMapping]:
    return query.apply(store.list())


@dataclass
class FallbackCellRunMappingDesk:
    """Moves fallback cell run mappings through their life cycle and keeps a journal of what it did."""

    store: FallbackCellRunMappingStore
    validator: FallbackCellRunMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCellRunMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCellRunMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_cell_run_mapping_desk(
    store: FallbackCellRunMappingStore,
    clock: Clock,
) -> FallbackCellRunMappingDesk:
    return FallbackCellRunMappingDesk(
        store=store,
        validator=default_fallback_cell_run_mapping_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_cell_run_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_cell_run_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_cell_run_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
