"""Sync run adjustments: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class SyncRunAdjustmentStatus(StrEnum):
    """Where a sync run adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SyncRunAdjustment:
    """A sync run adjustment as the sync run team keeps it."""

    code: str
    label: str
    freshness_hours: int
    retries: int
    title: str
    timezone: str
    approved: bool
    owner_id: str
    unit: str
    ends_at: int
    status: SyncRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SyncRunAdjustmentStatus) -> bool:
        match self.status:
            case SyncRunAdjustmentStatus.PLANNED:
                match next_:
                    case SyncRunAdjustmentStatus.COMPLETED:
                        return True
                return False
            case SyncRunAdjustmentStatus.SCHEDULED:
                match next_:
                    case SyncRunAdjustmentStatus.IN_PROGRESS:
                        return True
                return False
            case SyncRunAdjustmentStatus.IN_PROGRESS:
                return next_ == SyncRunAdjustmentStatus.COMPLETED
            case SyncRunAdjustmentStatus.COMPLETED:
                return next_ == SyncRunAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: SyncRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'sync run adjustment'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.ends_at) + float(self.retries), 2)

    def copy(self) -> SyncRunAdjustment:
        return SyncRunAdjustment(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            title=self.title,
            timezone=self.timezone,
            approved=self.approved,
            owner_id=self.owner_id,
            unit=self.unit,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_sync_run_adjustment(code: str, label: str) -> SyncRunAdjustment:
    """Starts a sync run adjustment in status planned."""
    return SyncRunAdjustment(
        code=code,
        label=label,
        freshness_hours=0,
        retries=0,
        title="",
        timezone="",
        approved=False,
        owner_id="",
        unit="",
        ends_at=0,
        status=SyncRunAdjustmentStatus.PLANNED,
    )


class SyncRunAdjustmentRule(Protocol):
    """A rule a sync run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunAdjustment) -> list[str]: ...


@dataclass
class SyncRunAdjustmentRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunAdjustment) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class SyncRunAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: SyncRunAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunAdjustmentAllowedUnitRule:
    allowed: list[str]

    def check(self, item: SyncRunAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is below minimum"]
        return []


@dataclass
class SyncRunAdjustmentValidator:
    """Runs every rule of a sync run adjustment."""

    rules: list[SyncRunAdjustmentRule]

    def validate(self, item: SyncRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_adjustment_validator() -> SyncRunAdjustmentValidator:
    return SyncRunAdjustmentValidator(
        rules=[SyncRunAdjustmentRetriesRangeRule(min=64, max=120), SyncRunAdjustmentRequiredCodeRule(message="sync run adjustment needs an entry"), SyncRunAdjustmentAllowedUnitRule(allowed=["scheduled"])],
    )


class SyncRunAdjustmentStore(Protocol):
    """Keeps sync run adjustments by code."""

    def find(self, code: str) -> SyncRunAdjustment | None: ...

    def save(self, item: SyncRunAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunAdjustment]: ...


@dataclass
class MemorySyncRunAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunAdjustment]
    order: list[str]

    def find(self, code: str) -> SyncRunAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunAdjustment) -> None:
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

    def list(self) -> list[SyncRunAdjustment]:
        out: list[SyncRunAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_adjustment_store() -> SyncRunAdjustmentStore:
    return MemorySyncRunAdjustmentStore(items={}, order=[])


@dataclass
class CachedSyncRunAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunAdjustmentStore
    entries: dict[str, SyncRunAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunAdjustment]:
        return self.inner.list()


def new_cached_sync_run_adjustment_store(
    inner: MemorySyncRunAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> SyncRunAdjustmentStore:
    return CachedSyncRunAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunAdjustmentQuery:
    """Selects sync run adjustments. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunAdjustment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunAdjustment]) -> list[SyncRunAdjustment]:
        matched: list[SyncRunAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_adjustments(
    store: SyncRunAdjustmentStore,
    query: SyncRunAdjustmentQuery,
) -> list[SyncRunAdjustment]:
    return query.apply(store.list())


class SyncRunAdjustmentAdjuster(Protocol):
    """One step of the sync run adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunAdjustment, value: float) -> float: ...


@dataclass
class TieredSyncRunAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunAdjustmentRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: SyncRunAdjustment, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentSyncRunAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSyncRunAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunAdjustmentEngine:
    """Runs the sync run adjustment steps in order and keeps a trace of each."""

    steps: list[SyncRunAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunAdjustment) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_adjustment_engine(flags: Registry) -> SyncRunAdjustmentEngine:
    return SyncRunAdjustmentEngine(
        steps=[TieredSyncRunAdjustmentAdjuster(bounds=[864.0, 8899.0], rates=[1.17, 1.08]), SyncRunAdjustmentRetriesOffsetAdjuster(weight=1.89), PercentSyncRunAdjustmentAdjuster(percent=2.9), CapSyncRunAdjustmentAdjuster(cap=8942.0), FlaggedSyncRunAdjustmentAdjuster(flags=flags, flag="sync-run-adjustment-scheduled", percent=4.2)],
        trace=[],
        floor=0.8,
        ceiling=35857.8,
    )


@dataclass
class SyncRunAdjustmentView:
    """How screens and exports show a sync run adjustment."""

    code: str
    label: str
    freshness_hours_text: str
    retries: str
    title: str
    timezone: str
    approved: str
    owner_id_text: str
    unit: str
    ends_at: str
    status_label: str


def to_sync_run_adjustment_view(item: SyncRunAdjustment) -> SyncRunAdjustmentView:
    return SyncRunAdjustmentView(
        code=item.code,
        label=item.label,
        freshness_hours_text=str(item.freshness_hours),
        retries=str(item.retries),
        title=item.title,
        timezone=item.timezone,
        approved=f"{item.approved}",
        owner_id_text=item.owner_id,
        unit=item.unit,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_adjustment_views(items: list[SyncRunAdjustment]) -> list[SyncRunAdjustmentView]:
    views: list[SyncRunAdjustmentView] = []
    for item in items:
        views.append(to_sync_run_adjustment_view(item))
    return views


def sum_sync_run_adjustment_view(view: SyncRunAdjustmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_retries = int(view.retries)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_freshness_hours) + float(parsed_retries) + float(parsed_ends_at)


@dataclass
class SyncRunAdjustmentDesk:
    """Moves sync run adjustments through their life cycle and keeps a journal of what it did."""

    store: SyncRunAdjustmentStore
    validator: SyncRunAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run adjustment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_sync_run_adjustment_desk(
    store: SyncRunAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> SyncRunAdjustmentDesk:
    return SyncRunAdjustmentDesk(
        store=store,
        validator=default_sync_run_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_adjustment_engine(flags),
    )


def normalize_sync_run_adjustment_code(code: str) -> str:
    """Puts a sync run adjustment code in its canonical SRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRA-"):
        return clean
    return f"SRA-{clean.replace(' ', '-')}"


def sync_run_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74320.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74320.0:
            break
        spent += amount
        accepted += 1
    return accepted


def sync_run_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_sync_run_adjustment(score: float) -> str:
    """Names the band a sync run adjustment score falls in."""
    if score < 54.6:
        return "watch"
    if score < 69.3:
        return "critical"
    return "medium"
