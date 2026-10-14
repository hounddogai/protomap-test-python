"""Cache entry checkpoints: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.template.adaptive_join_path_template import (
    AdaptiveJoinPathTemplate,
    classify_adaptive_join_path_template,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class CacheEntryCheckpointStatus(StrEnum):
    """Where a cache entry checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryCheckpoint:
    """One cache entry checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    owner_id: str
    archived: bool
    owner_team: str
    category: str
    status: CacheEntryCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryCheckpointStatus) -> bool:
        match self.status:
            case CacheEntryCheckpointStatus.CREATED:
                return next_ == CacheEntryCheckpointStatus.VALIDATED or next_ == CacheEntryCheckpointStatus.RETIRED
            case CacheEntryCheckpointStatus.VALIDATED:
                return next_ == CacheEntryCheckpointStatus.RETIRED
            case CacheEntryCheckpointStatus.PUBLISHED:
                match next_:
                    case CacheEntryCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> CacheEntryCheckpoint:
        return CacheEntryCheckpoint(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            owner_id=self.owner_id,
            archived=self.archived,
            owner_team=self.owner_team,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cache_entry_checkpoint(code: str, label: str) -> CacheEntryCheckpoint:
    """Starts a cache entry checkpoint in status created."""
    return CacheEntryCheckpoint(
        code=code,
        label=label,
        quantity=0,
        owner_id="",
        archived=False,
        owner_team="",
        category="",
        status=CacheEntryCheckpointStatus.CREATED,
    )


class CacheEntryCheckpointRule(Protocol):
    """A rule a cache entry checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryCheckpoint) -> list[str]: ...


@dataclass
class CacheEntryCheckpointArchivedGuardRule:
    limit: int

    def check(self, item: CacheEntryCheckpoint) -> list[str]:
        if item.archived and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while archived"]
        return []


@dataclass
class CacheEntryCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryCheckpoint) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryCheckpointValidator:
    """Runs every rule of a cache entry checkpoint."""

    rules: list[CacheEntryCheckpointRule]

    def validate(self, item: CacheEntryCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_checkpoint_validator() -> CacheEntryCheckpointValidator:
    return CacheEntryCheckpointValidator(
        rules=[CacheEntryCheckpointArchivedGuardRule(limit=80), CacheEntryCheckpointCodeLengthRule(max_length=86400), CacheEntryCheckpointQuantityRangeRule(min=64, max=64)],
    )


class CacheEntryCheckpointStore(Protocol):
    """Keeps cache entry checkpoints by code."""

    def find(self, code: str) -> CacheEntryCheckpoint | None: ...

    def save(self, item: CacheEntryCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryCheckpoint]: ...


@dataclass
class MemoryCacheEntryCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryCheckpoint]
    order: list[str]

    def find(self, code: str) -> CacheEntryCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryCheckpoint) -> None:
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

    def list(self) -> list[CacheEntryCheckpoint]:
        out: list[CacheEntryCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_checkpoint_store() -> CacheEntryCheckpointStore:
    return MemoryCacheEntryCheckpointStore(items={}, order=[])


@dataclass
class CachedCacheEntryCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryCheckpointStore
    entries: dict[str, CacheEntryCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryCheckpoint]:
        return self.inner.list()


def new_cached_cache_entry_checkpoint_store(
    inner: MemoryCacheEntryCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryCheckpointStore:
    return CachedCacheEntryCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryCheckpointQuery:
    """Selects cache entry checkpoints. Empty fields match all."""

    owner_team: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryCheckpoint) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryCheckpoint]) -> list[CacheEntryCheckpoint]:
        matched: list[CacheEntryCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_checkpoints(
    store: CacheEntryCheckpointStore,
    query: CacheEntryCheckpointQuery,
) -> list[CacheEntryCheckpoint]:
    return query.apply(store.list())


class CacheEntryCheckpointStep(Protocol):
    """One step of the cache entry checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryCheckpoint, value: float) -> float: ...


@dataclass
class CacheEntryCheckpointQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: CacheEntryCheckpoint, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentCacheEntryCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCacheEntryCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCacheEntryCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryCheckpointEngine:
    """Runs the cache entry checkpoint steps in order and keeps a trace of each."""

    steps: list[CacheEntryCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_checkpoint_engine(flags: Registry) -> CacheEntryCheckpointEngine:
    return CacheEntryCheckpointEngine(
        steps=[CacheEntryCheckpointQuantityOffsetAdjuster(weight=0.03), PercentCacheEntryCheckpointAdjuster(percent=20.8), FlaggedCacheEntryCheckpointAdjuster(flags=flags, flag="cache-entry-checkpoint-primary", percent=-1.1), CapCacheEntryCheckpointAdjuster(cap=28041.0)],
        trace=[],
        floor=0.7,
        ceiling=46029.4,
    )


@dataclass
class CacheEntryCheckpointDesk:
    """Moves cache entry checkpoints through their life cycle and keeps a journal of what it did."""

    store: CacheEntryCheckpointStore
    validator: CacheEntryCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryCheckpointStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryCheckpointStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry checkpoint {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_cache_entry_checkpoint_desk(
    store: CacheEntryCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryCheckpointDesk:
    return CacheEntryCheckpointDesk(
        store=store,
        validator=default_cache_entry_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_checkpoint_engine(flags),
    )


def merge_cache_entry_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cache_entry_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_join_path_templates_for_checkpoint(
    items: list[AdaptiveJoinPathTemplate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_cache_entry_checkpoints_from_template(
    items: list[AdaptiveJoinPathTemplate],
) -> list[CacheEntryCheckpoint]:
    out: list[CacheEntryCheckpoint] = []
    for item in items:
        derived = new_cache_entry_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_cache_entry_checkpoint(item: CacheEntryCheckpoint) -> str:
    return classify_adaptive_join_path_template(item.measured_value())
