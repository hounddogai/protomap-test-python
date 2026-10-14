"""Cache entry windows: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CacheEntryWindowStatus(StrEnum):
    """Where a cache entry window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CacheEntryWindow:
    """A cache entry window. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    margin: float
    updated_at: int
    created_at: int
    revision: int
    quantity: int
    archived: bool
    description: str
    reviewer: str
    status: CacheEntryWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryWindowStatus) -> bool:
        match self.status:
            case CacheEntryWindowStatus.NEW:
                return next_ == CacheEntryWindowStatus.RUNNING or next_ == CacheEntryWindowStatus.DONE
            case CacheEntryWindowStatus.QUEUED:
                match next_:
                    case CacheEntryWindowStatus.RUNNING | CacheEntryWindowStatus.FAILED:
                        return True
                return False
            case CacheEntryWindowStatus.RUNNING:
                match next_:
                    case CacheEntryWindowStatus.DONE:
                        return True
                return False
            case CacheEntryWindowStatus.DONE:
                return next_ == CacheEntryWindowStatus.FAILED
        return False

    def move_to(self, next_: CacheEntryWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_value(self) -> float:
        return round(float(self.revision) + self.margin, 2)

    def copy(self) -> CacheEntryWindow:
        return CacheEntryWindow(
            code=self.code,
            title=self.title,
            notes=self.notes,
            margin=self.margin,
            updated_at=self.updated_at,
            created_at=self.created_at,
            revision=self.revision,
            quantity=self.quantity,
            archived=self.archived,
            description=self.description,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cache_entry_window(code: str, title: str) -> CacheEntryWindow:
    """Starts a cache entry window in status new."""
    return CacheEntryWindow(
        code=code,
        title=title,
        notes="",
        margin=0.0,
        updated_at=0,
        created_at=0,
        revision=0,
        quantity=0,
        archived=False,
        description="",
        reviewer="",
        status=CacheEntryWindowStatus.NEW,
    )


class CacheEntryWindowRule(Protocol):
    """A rule a cache entry window must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryWindow) -> list[str]: ...


@dataclass
class CacheEntryWindowRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryWindowCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryWindow) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryWindowArchivedGuardRule:
    limit: float

    def check(self, item: CacheEntryWindow) -> list[str]:
        if item.archived and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while archived"]
        return []


@dataclass
class CacheEntryWindowCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryWindowValidator:
    """Runs every rule of a cache entry window."""

    rules: list[CacheEntryWindowRule]

    def validate(self, item: CacheEntryWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_window_validator() -> CacheEntryWindowValidator:
    return CacheEntryWindowValidator(
        rules=[CacheEntryWindowRequiredCodeRule(message="cache entry window needs this field"), CacheEntryWindowCreatedAtRangeRule(min=86400, max=86400), CacheEntryWindowArchivedGuardRule(limit=4.3), CacheEntryWindowCodeLengthRule(max_length=1000)],
    )


class CacheEntryWindowStore(Protocol):
    """Keeps cache entry windows by code."""

    def find(self, code: str) -> CacheEntryWindow | None: ...

    def save(self, item: CacheEntryWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryWindow]: ...


@dataclass
class MemoryCacheEntryWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryWindow]
    order: list[str]

    def find(self, code: str) -> CacheEntryWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryWindow) -> None:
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

    def list(self) -> list[CacheEntryWindow]:
        out: list[CacheEntryWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_window_store() -> CacheEntryWindowStore:
    return MemoryCacheEntryWindowStore(items={}, order=[])


@dataclass
class CachedCacheEntryWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryWindowStore
    entries: dict[str, CacheEntryWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryWindow]:
        return self.inner.list()


def new_cached_cache_entry_window_store(
    inner: MemoryCacheEntryWindowStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryWindowStore:
    return CachedCacheEntryWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryWindowQuery:
    """Selects cache entry windows. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryWindow]) -> list[CacheEntryWindow]:
        matched: list[CacheEntryWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_windows(store: CacheEntryWindowStore, query: CacheEntryWindowQuery) -> list[CacheEntryWindow]:
    return query.apply(store.list())


class CacheEntryWindowStep(Protocol):
    """One step of the cache entry window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryWindow, value: float) -> float: ...


@dataclass
class TieredCacheEntryWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCacheEntryWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCacheEntryWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CacheEntryWindowCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: CacheEntryWindow, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedCacheEntryWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryWindowEngine:
    """Runs the cache entry window steps in order and keeps a trace of each."""

    steps: list[CacheEntryWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryWindow) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[CacheEntryWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_window_engine(flags: Registry) -> CacheEntryWindowEngine:
    return CacheEntryWindowEngine(
        steps=[TieredCacheEntryWindowAdjuster(bounds=[891.0, 1956.0, 4128.0, 7450.0], rates=[1.14, 1.11, 0.82, 0.82]), CapCacheEntryWindowAdjuster(cap=19547.0), MinimumCacheEntryWindowAdjuster(minimum=22.6), CacheEntryWindowCreatedAtOffsetAdjuster(weight=1.47), FlaggedCacheEntryWindowAdjuster(flags=flags, flag="cache-entry-window-tiered", percent=7.1)],
        trace=[],
        floor=4.9,
        ceiling=49607.2,
    )


@dataclass
class CacheEntryWindowView:
    """How screens and exports show a cache entry window."""

    code: str
    title: str
    notes_text: str
    margin: str
    updated_at: str
    created_at: str
    revision: str
    quantity: str
    archived: str
    description: str
    reviewer: str
    status_label: str


def to_cache_entry_window_view(item: CacheEntryWindow) -> CacheEntryWindowView:
    return CacheEntryWindowView(
        code=item.code,
        title=item.title,
        notes_text=item.notes,
        margin=format(item.margin, ".2f"),
        updated_at=str(item.updated_at),
        created_at=str(item.created_at),
        revision=str(item.revision),
        quantity=str(item.quantity),
        archived=f"{item.archived}",
        description=item.description,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_window_views(items: list[CacheEntryWindow]) -> list[CacheEntryWindowView]:
    views: list[CacheEntryWindowView] = []
    for item in items:
        views.append(to_cache_entry_window_view(item))
    return views


def sum_cache_entry_window_view(view: CacheEntryWindowView) -> float:
    parsed_margin = float(view.margin)
    parsed_updated_at = int(view.updated_at)
    parsed_created_at = int(view.created_at)
    return parsed_margin + float(parsed_updated_at) + float(parsed_created_at)


@dataclass
class CacheEntryWindowCoordinator:
    """Moves cache entry windows through their life cycle and keeps a journal of what it did."""

    store: CacheEntryWindowStore
    validator: CacheEntryWindowValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry window {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_cache_entry_window_coordinator(
    store: CacheEntryWindowStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryWindowCoordinator:
    return CacheEntryWindowCoordinator(
        store=store,
        validator=default_cache_entry_window_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_window_engine(flags),
    )


def normalize_cache_entry_window_code(code: str) -> str:
    """Puts a cache entry window code in its canonical CEW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEW-"):
        return clean
    return f"CEW-{clean.replace(' ', '-')}"


def cache_entry_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
