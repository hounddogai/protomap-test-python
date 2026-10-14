"""Batched cell run mappings: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class BatchedCellRunMappingStatus(StrEnum):
    """Where a batched cell run mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedCellRunMapping:
    """A batched cell run mapping as the cell run team keeps it."""

    code: str
    name: str
    sample_rate: float
    locale: str
    ceiling: float
    floor_value: float
    maximum: float
    null_ratio: float
    status: BatchedCellRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCellRunMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedCellRunMappingStatus) -> bool:
        match self.status:
            case BatchedCellRunMappingStatus.PLANNED:
                match next_:
                    case BatchedCellRunMappingStatus.COMPLETED | BatchedCellRunMappingStatus.CANCELLED:
                        return True
                return False
            case BatchedCellRunMappingStatus.SCHEDULED:
                return next_ == BatchedCellRunMappingStatus.IN_PROGRESS or next_ == BatchedCellRunMappingStatus.CANCELLED
            case BatchedCellRunMappingStatus.IN_PROGRESS:
                return next_ == BatchedCellRunMappingStatus.COMPLETED
            case BatchedCellRunMappingStatus.COMPLETED:
                return next_ == BatchedCellRunMappingStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedCellRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cell run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(self.maximum * self.floor_value, 2)

    def copy(self) -> BatchedCellRunMapping:
        return BatchedCellRunMapping(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            locale=self.locale,
            ceiling=self.ceiling,
            floor_value=self.floor_value,
            maximum=self.maximum,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_cell_run_mapping(code: str, name: str) -> BatchedCellRunMapping:
    """Starts a batched cell run mapping in status planned."""
    return BatchedCellRunMapping(
        code=code,
        name=name,
        sample_rate=0.0,
        locale="",
        ceiling=0.0,
        floor_value=0.0,
        maximum=0.0,
        null_ratio=0.0,
        status=BatchedCellRunMappingStatus.PLANNED,
    )


class BatchedCellRunMappingRule(Protocol):
    """A rule a batched cell run mapping must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCellRunMapping) -> list[str]: ...


@dataclass
class BatchedCellRunMappingRequiredLocaleRule:
    message: str

    def check(self, item: BatchedCellRunMapping) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunMappingSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedCellRunMapping) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedCellRunMappingRequiredCodeRule:
    message: str

    def check(self, item: BatchedCellRunMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunMappingRequiredNameRule:
    message: str

    def check(self, item: BatchedCellRunMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedCellRunMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class BatchedCellRunMappingValidator:
    """Runs every rule of a batched cell run mapping."""

    rules: list[BatchedCellRunMappingRule]

    def validate(self, item: BatchedCellRunMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedCellRunMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCellRunMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cell_run_mapping_validator() -> BatchedCellRunMappingValidator:
    return BatchedCellRunMappingValidator(
        rules=[BatchedCellRunMappingRequiredLocaleRule(message="batched cell run mapping needs a value"), BatchedCellRunMappingSampleRateRangeRule(min=5.2, max=2914.1), BatchedCellRunMappingRequiredCodeRule(message="batched cell run mapping needs this field"), BatchedCellRunMappingRequiredNameRule(message="batched cell run mapping needs this field"), BatchedCellRunMappingAllowedCodeRule(allowed=["adaptive", "fallback", "capped"])],
    )


class BatchedCellRunMappingStore(Protocol):
    """Keeps batched cell run mappings by code."""

    def find(self, code: str) -> BatchedCellRunMapping | None: ...

    def save(self, item: BatchedCellRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCellRunMapping]: ...


@dataclass
class MemoryBatchedCellRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCellRunMapping]
    order: list[str]

    def find(self, code: str) -> BatchedCellRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCellRunMapping) -> None:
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

    def list(self) -> list[BatchedCellRunMapping]:
        out: list[BatchedCellRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_cell_run_mapping_store() -> BatchedCellRunMappingStore:
    return MemoryBatchedCellRunMappingStore(items={}, order=[])


@dataclass
class CachedBatchedCellRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCellRunMappingStore
    entries: dict[str, BatchedCellRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCellRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCellRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCellRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCellRunMapping]:
        return self.inner.list()


def new_cached_batched_cell_run_mapping_store(
    inner: MemoryBatchedCellRunMappingStore,
    ttl: int,
    clock: Clock,
) -> BatchedCellRunMappingStore:
    return CachedBatchedCellRunMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCellRunMappingQuery:
    """Selects batched cell run mappings. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCellRunMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCellRunMapping]) -> list[BatchedCellRunMapping]:
        matched: list[BatchedCellRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_cell_run_mappings(
    store: BatchedCellRunMappingStore,
    query: BatchedCellRunMappingQuery,
) -> list[BatchedCellRunMapping]:
    return query.apply(store.list())


@dataclass
class BatchedCellRunMappingView:
    """How screens and exports show a batched cell run mapping."""

    code_text: str
    name: str
    sample_rate: str
    locale_text: str
    ceiling_text: str
    floor_value: str
    maximum_text: str
    null_ratio_text: str
    status_label: str


def to_batched_cell_run_mapping_view(item: BatchedCellRunMapping) -> BatchedCellRunMappingView:
    return BatchedCellRunMappingView(
        code_text=item.code,
        name=truncate(item.name, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        locale_text=item.locale,
        ceiling_text=format(item.ceiling, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_cell_run_mapping_views(items: list[BatchedCellRunMapping]) -> list[BatchedCellRunMappingView]:
    views: list[BatchedCellRunMappingView] = []
    for item in items:
        views.append(to_batched_cell_run_mapping_view(item))
    return views


def sum_batched_cell_run_mapping_view(view: BatchedCellRunMappingView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_ceiling = float(view.ceiling_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_sample_rate + parsed_ceiling + parsed_floor_value


@dataclass
class BatchedCellRunMappingService:
    """Moves batched cell run mappings through their life cycle and keeps a journal of what it did."""

    store: BatchedCellRunMappingStore
    validator: BatchedCellRunMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCellRunMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCellRunMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_batched_cell_run_mapping_service(
    store: BatchedCellRunMappingStore,
    clock: Clock,
) -> BatchedCellRunMappingService:
    return BatchedCellRunMappingService(
        store=store,
        validator=default_batched_cell_run_mapping_validator(),
        clock=clock,
        journal=[],
    )


def batched_cell_run_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def batched_cell_run_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
