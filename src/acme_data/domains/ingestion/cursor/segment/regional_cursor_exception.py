"""Regional cursor exceptions: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RegionalCursorExceptionStatus(StrEnum):
    """Where a regional cursor exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalCursorException:
    """One regional cursor exception, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    reviewer: str
    dataset_id: str
    margin: float
    partition: str
    status: RegionalCursorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCursorExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalCursorExceptionStatus) -> bool:
        match self.status:
            case RegionalCursorExceptionStatus.DRAFT:
                return next_ == RegionalCursorExceptionStatus.PENDING or next_ == RegionalCursorExceptionStatus.CLOSED
            case RegionalCursorExceptionStatus.PENDING:
                return next_ == RegionalCursorExceptionStatus.ACTIVE or next_ == RegionalCursorExceptionStatus.CLOSED
            case RegionalCursorExceptionStatus.ACTIVE:
                match next_:
                    case RegionalCursorExceptionStatus.CLOSED:
                        return True
                return False
            case RegionalCursorExceptionStatus.SUSPENDED:
                match next_:
                    case RegionalCursorExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCursorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cursor exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> RegionalCursorException:
        return RegionalCursorException(
            code=self.code,
            name=self.name,
            column=self.column,
            reviewer=self.reviewer,
            dataset_id=self.dataset_id,
            margin=self.margin,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_cursor_exception(code: str, name: str) -> RegionalCursorException:
    """Starts a regional cursor exception in status draft."""
    return RegionalCursorException(
        code=code,
        name=name,
        column="",
        reviewer="",
        dataset_id="",
        margin=0.0,
        partition="",
        status=RegionalCursorExceptionStatus.DRAFT,
    )


class RegionalCursorExceptionStore(Protocol):
    """Keeps regional cursor exceptions by code."""

    def find(self, code: str) -> RegionalCursorException | None: ...

    def save(self, item: RegionalCursorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCursorException]: ...


@dataclass
class MemoryRegionalCursorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCursorException]
    order: list[str]

    def find(self, code: str) -> RegionalCursorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCursorException) -> None:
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

    def list(self) -> list[RegionalCursorException]:
        out: list[RegionalCursorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cursor_exception_store() -> RegionalCursorExceptionStore:
    return MemoryRegionalCursorExceptionStore(items={}, order=[])


@dataclass
class CachedRegionalCursorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCursorExceptionStore
    entries: dict[str, RegionalCursorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCursorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCursorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCursorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCursorException]:
        return self.inner.list()


def new_cached_regional_cursor_exception_store(
    inner: MemoryRegionalCursorExceptionStore,
    ttl: int,
    clock: Clock,
) -> RegionalCursorExceptionStore:
    return CachedRegionalCursorExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCursorExceptionQuery:
    """Selects regional cursor exceptions. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCursorException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCursorException]) -> list[RegionalCursorException]:
        matched: list[RegionalCursorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cursor_exceptions(
    store: RegionalCursorExceptionStore,
    query: RegionalCursorExceptionQuery,
) -> list[RegionalCursorException]:
    return query.apply(store.list())


class RegionalCursorExceptionStep(Protocol):
    """One step of the regional cursor exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCursorException, value: float) -> float: ...


@dataclass
class MinimumRegionalCursorExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCursorException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalCursorExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCursorException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalCursorExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCursorException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRegionalCursorExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCursorException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalCursorExceptionEngine:
    """Runs the regional cursor exception steps in order and keeps a trace of each."""

    steps: list[RegionalCursorExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalCursorException) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCursorException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_cursor_exception_engine(flags: Registry) -> RegionalCursorExceptionEngine:
    return RegionalCursorExceptionEngine(
        steps=[MinimumRegionalCursorExceptionAdjuster(minimum=33.5), FlaggedRegionalCursorExceptionAdjuster(flags=flags, flag="regional-cursor-exception-primary", percent=-3.3), TieredRegionalCursorExceptionAdjuster(bounds=[8965.0, 9341.0], rates=[0.86, 0.84]), CapRegionalCursorExceptionAdjuster(cap=40546.0)],
        trace=[],
        floor=1.9,
        ceiling=50414.5,
    )


@dataclass
class RegionalCursorExceptionView:
    """How screens and exports show a regional cursor exception."""

    code: str
    name: str
    column_text: str
    reviewer: str
    dataset_id: str
    margin_text: str
    partition: str
    status_label: str


def to_regional_cursor_exception_view(item: RegionalCursorException) -> RegionalCursorExceptionView:
    return RegionalCursorExceptionView(
        code=item.code,
        name=item.name,
        column_text=item.column,
        reviewer=truncate(item.reviewer, 120),
        dataset_id=item.dataset_id,
        margin_text=format(item.margin, ".2f"),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_regional_cursor_exception_views(items: list[RegionalCursorException]) -> list[RegionalCursorExceptionView]:
    views: list[RegionalCursorExceptionView] = []
    for item in items:
        views.append(to_regional_cursor_exception_view(item))
    return views


def sum_regional_cursor_exception_view(view: RegionalCursorExceptionView) -> float:
    parsed_margin = float(view.margin_text)
    return parsed_margin


def regional_cursor_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_regional_cursor_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_cursor_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
