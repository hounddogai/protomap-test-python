"""View exceptions: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.snapshot.global_measure_tier import normalize_global_measure_tier_code
from acme_data.domains.semantic.measure.snapshot.measure_record import MeasureRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class ViewExceptionStatus(StrEnum):
    """Where a view exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ViewException:
    """A view exception as the view team keeps it."""

    code: str
    label: str
    sample_rate: float
    minimum: float
    visible: bool
    ratio: float
    status: ViewExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ViewExceptionStatus) -> bool:
        match self.status:
            case ViewExceptionStatus.CREATED:
                match next_:
                    case ViewExceptionStatus.VALIDATED | ViewExceptionStatus.RETIRED:
                        return True
                return False
            case ViewExceptionStatus.VALIDATED:
                return next_ == ViewExceptionStatus.PUBLISHED or next_ == ViewExceptionStatus.RETIRED
            case ViewExceptionStatus.PUBLISHED:
                match next_:
                    case ViewExceptionStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'view exception'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.minimum - self.sample_rate, 2)

    def copy(self) -> ViewException:
        return ViewException(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            minimum=self.minimum,
            visible=self.visible,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_view_exception(code: str, label: str) -> ViewException:
    """Starts a view exception in status created."""
    return ViewException(
        code=code,
        label=label,
        sample_rate=0.0,
        minimum=0.0,
        visible=False,
        ratio=0.0,
        status=ViewExceptionStatus.CREATED,
    )


class ViewExceptionStore(Protocol):
    """Keeps view exceptions by code."""

    def find(self, code: str) -> ViewException | None: ...

    def save(self, item: ViewException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewException]: ...


@dataclass
class MemoryViewExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewException]
    order: list[str]

    def find(self, code: str) -> ViewException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewException) -> None:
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

    def list(self) -> list[ViewException]:
        out: list[ViewException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_exception_store() -> ViewExceptionStore:
    return MemoryViewExceptionStore(items={}, order=[])


@dataclass
class CachedViewExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewExceptionStore
    entries: dict[str, ViewException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewException]:
        return self.inner.list()


def new_cached_view_exception_store(inner: MemoryViewExceptionStore, ttl: int, clock: Clock) -> ViewExceptionStore:
    return CachedViewExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewExceptionQuery:
    """Selects view exceptions. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewException]) -> list[ViewException]:
        matched: list[ViewException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_exceptions(store: ViewExceptionStore, query: ViewExceptionQuery) -> list[ViewException]:
    return query.apply(store.list())


def merge_view_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_view_exception(score: float) -> str:
    """Names the band a view exception score falls in."""
    if score < 14.2:
        return "critical"
    if score < 27.3:
        return "medium"
    if score < 45.4:
        return "minimal"
    return "watch"


def summarize_measure_records_for_exception(items: list[MeasureRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_view_exceptions_from_record(items: list[MeasureRecord]) -> list[ViewException]:
    out: list[ViewException] = []
    for item in items:
        derived = new_view_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_view_exception(item: ViewException) -> str:
    return normalize_global_measure_tier_code(item.code)
