"""Sync run mappings: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SyncRunMappingStatus(StrEnum):
    """Where a sync run mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SyncRunMapping:
    """A sync run mapping as the sync run team keeps it."""

    code: str
    name: str
    title: str
    approved: bool
    capacity: int
    bytes_scanned: int
    grace_days: int
    schema_version: int
    revision: int
    status: SyncRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunMappingStatus) -> bool:
        match self.status:
            case SyncRunMappingStatus.CREATED:
                match next_:
                    case SyncRunMappingStatus.RETIRED:
                        return True
                return False
            case SyncRunMappingStatus.VALIDATED:
                match next_:
                    case SyncRunMappingStatus.PUBLISHED | SyncRunMappingStatus.RETIRED:
                        return True
                return False
            case SyncRunMappingStatus.PUBLISHED:
                return next_ == SyncRunMappingStatus.RETIRED
        return False

    def move_to(self, next_: SyncRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.capacity) * float(self.grace_days), 2)

    def copy(self) -> SyncRunMapping:
        return SyncRunMapping(
            code=self.code,
            name=self.name,
            title=self.title,
            approved=self.approved,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_mapping(code: str, name: str) -> SyncRunMapping:
    """Starts a sync run mapping in status created."""
    return SyncRunMapping(
        code=code,
        name=name,
        title="",
        approved=False,
        capacity=0,
        bytes_scanned=0,
        grace_days=0,
        schema_version=0,
        revision=0,
        status=SyncRunMappingStatus.CREATED,
    )


class SyncRunMappingRule(Protocol):
    """A rule a sync run mapping must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunMapping) -> list[str]: ...


@dataclass
class SyncRunMappingApprovedGuardRule:
    limit: int

    def check(self, item: SyncRunMapping) -> list[str]:
        if item.approved and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while approved"]
        return []


@dataclass
class SyncRunMappingCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunMappingRequiredCodeRule:
    message: str

    def check(self, item: SyncRunMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunMappingValidator:
    """Runs every rule of a sync run mapping."""

    rules: list[SyncRunMappingRule]

    def validate(self, item: SyncRunMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_mapping_validator() -> SyncRunMappingValidator:
    return SyncRunMappingValidator(
        rules=[SyncRunMappingApprovedGuardRule(limit=32), SyncRunMappingCodeLengthRule(max_length=16), SyncRunMappingRequiredCodeRule(message="sync run mapping needs a value")],
    )


class SyncRunMappingStore(Protocol):
    """Keeps sync run mappings by code."""

    def find(self, code: str) -> SyncRunMapping | None: ...

    def save(self, item: SyncRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunMapping]: ...


@dataclass
class MemorySyncRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunMapping]
    order: list[str]

    def find(self, code: str) -> SyncRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunMapping) -> None:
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

    def list(self) -> list[SyncRunMapping]:
        out: list[SyncRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_mapping_store() -> SyncRunMappingStore:
    return MemorySyncRunMappingStore(items={}, order=[])


@dataclass
class CachedSyncRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunMappingStore
    entries: dict[str, SyncRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunMapping]:
        return self.inner.list()


def new_cached_sync_run_mapping_store(
    inner: MemorySyncRunMappingStore,
    ttl: int,
    clock: Clock,
) -> SyncRunMappingStore:
    return CachedSyncRunMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunMappingQuery:
    """Selects sync run mappings. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunMapping]) -> list[SyncRunMapping]:
        matched: list[SyncRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_mappings(store: SyncRunMappingStore, query: SyncRunMappingQuery) -> list[SyncRunMapping]:
    return query.apply(store.list())


class SyncRunMappingStep(Protocol):
    """One step of the sync run mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunMapping, value: float) -> float: ...


@dataclass
class RoundingSyncRunMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunMappingRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SyncRunMapping, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class TieredSyncRunMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSyncRunMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSyncRunMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSyncRunMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SyncRunMappingEngine:
    """Runs the sync run mapping steps in order and keeps a trace of each."""

    steps: list[SyncRunMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunMapping) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_mapping_engine() -> SyncRunMappingEngine:
    return SyncRunMappingEngine(
        steps=[RoundingSyncRunMappingAdjuster(step=0.5), SyncRunMappingRevisionOffsetAdjuster(weight=1.77), TieredSyncRunMappingAdjuster(bounds=[1120.0, 1558.0, 1846.0, 4627.0], rates=[0.81, 1.07, 1.13, 1.01]), CapSyncRunMappingAdjuster(cap=17733.0), PercentSyncRunMappingAdjuster(percent=-1.4), MinimumSyncRunMappingAdjuster(minimum=13.5)],
        trace=[],
        floor=0.2,
        ceiling=46350.1,
    )


@dataclass
class SyncRunMappingView:
    """How screens and exports show a sync run mapping."""

    code: str
    name: str
    title: str
    approved_text: str
    capacity: str
    bytes_scanned: str
    grace_days: str
    schema_version: str
    revision: str
    status_label: str


def to_sync_run_mapping_view(item: SyncRunMapping) -> SyncRunMappingView:
    return SyncRunMappingView(
        code=truncate(item.code, 80),
        name=item.name,
        title=item.title,
        approved_text=f"{item.approved}",
        capacity=str(item.capacity),
        bytes_scanned=str(item.bytes_scanned),
        grace_days=str(item.grace_days),
        schema_version=str(item.schema_version),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_mapping_views(items: list[SyncRunMapping]) -> list[SyncRunMappingView]:
    views: list[SyncRunMappingView] = []
    for item in items:
        views.append(to_sync_run_mapping_view(item))
    return views


def sum_sync_run_mapping_view(view: SyncRunMappingView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_capacity) + float(parsed_bytes_scanned) + float(parsed_grace_days)


@dataclass
class SyncRunMappingDesk:
    """Moves sync run mappings through their life cycle and keeps a journal of what it did."""

    store: SyncRunMappingStore
    validator: SyncRunMappingValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run mapping {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_sync_run_mapping_desk(store: SyncRunMappingStore, clock: Clock) -> SyncRunMappingDesk:
    return SyncRunMappingDesk(
        store=store,
        validator=default_sync_run_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_mapping_engine(),
    )


def sync_run_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31599.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31599.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_sync_run_mapping_code(code: str) -> str:
    """Puts a sync run mapping code in its canonical SRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRM-"):
        return clean
    return f"SRM-{clean.replace(' ', '-')}"


def sync_run_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
