"""Regional sync run entries: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.reservation.batched_backfill_quota import classify_batched_backfill_quota
from acme_data.domains.ingestion.backfill.reservation.regional_backfill_reservation import (
    RegionalBackfillReservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalSyncRunEntryStatus(StrEnum):
    """Where a regional sync run entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalSyncRunEntry:
    """A regional sync run entry as the sync run team keeps it."""

    code: str
    title: str
    starts_at: int
    active: bool
    accuracy: float
    model_id: str
    status: RegionalSyncRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSyncRunEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalSyncRunEntryStatus) -> bool:
        match self.status:
            case RegionalSyncRunEntryStatus.DRAFT:
                match next_:
                    case RegionalSyncRunEntryStatus.SUSPENDED | RegionalSyncRunEntryStatus.CLOSED:
                        return True
                return False
            case RegionalSyncRunEntryStatus.PENDING:
                return next_ == RegionalSyncRunEntryStatus.ACTIVE or next_ == RegionalSyncRunEntryStatus.SUSPENDED
            case RegionalSyncRunEntryStatus.ACTIVE:
                return next_ == RegionalSyncRunEntryStatus.SUSPENDED
            case RegionalSyncRunEntryStatus.SUSPENDED:
                match next_:
                    case RegionalSyncRunEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSyncRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional sync run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'regional sync run entry'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) - self.accuracy, 2)

    def copy(self) -> RegionalSyncRunEntry:
        return RegionalSyncRunEntry(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            active=self.active,
            accuracy=self.accuracy,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_sync_run_entry(code: str, title: str) -> RegionalSyncRunEntry:
    """Starts a regional sync run entry in status draft."""
    return RegionalSyncRunEntry(
        code=code,
        title=title,
        starts_at=0,
        active=False,
        accuracy=0.0,
        model_id="",
        status=RegionalSyncRunEntryStatus.DRAFT,
    )


class RegionalSyncRunEntryRule(Protocol):
    """A rule a regional sync run entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSyncRunEntry) -> list[str]: ...


@dataclass
class RegionalSyncRunEntryCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSyncRunEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSyncRunEntryAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSyncRunEntry) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class RegionalSyncRunEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalSyncRunEntry) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalSyncRunEntryValidator:
    """Runs every rule of a regional sync run entry."""

    rules: list[RegionalSyncRunEntryRule]

    def validate(self, item: RegionalSyncRunEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalSyncRunEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSyncRunEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_sync_run_entry_validator() -> RegionalSyncRunEntryValidator:
    return RegionalSyncRunEntryValidator(
        rules=[RegionalSyncRunEntryCodeLengthRule(max_length=64), RegionalSyncRunEntryAccuracyRangeRule(min=6.5, max=2729.1), RegionalSyncRunEntryStartsAtRangeRule(min=64, max=120)],
    )


class RegionalSyncRunEntryStore(Protocol):
    """Keeps regional sync run entries by code."""

    def find(self, code: str) -> RegionalSyncRunEntry | None: ...

    def save(self, item: RegionalSyncRunEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSyncRunEntry]: ...


@dataclass
class MemoryRegionalSyncRunEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSyncRunEntry]
    order: list[str]

    def find(self, code: str) -> RegionalSyncRunEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSyncRunEntry) -> None:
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

    def list(self) -> list[RegionalSyncRunEntry]:
        out: list[RegionalSyncRunEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_sync_run_entry_store() -> RegionalSyncRunEntryStore:
    return MemoryRegionalSyncRunEntryStore(items={}, order=[])


@dataclass
class CachedRegionalSyncRunEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSyncRunEntryStore
    entries: dict[str, RegionalSyncRunEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSyncRunEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSyncRunEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSyncRunEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSyncRunEntry]:
        return self.inner.list()


def new_cached_regional_sync_run_entry_store(
    inner: MemoryRegionalSyncRunEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalSyncRunEntryStore:
    return CachedRegionalSyncRunEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSyncRunEntryQuery:
    """Selects regional sync run entries. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSyncRunEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSyncRunEntry]) -> list[RegionalSyncRunEntry]:
        matched: list[RegionalSyncRunEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_sync_run_entries(
    store: RegionalSyncRunEntryStore,
    query: RegionalSyncRunEntryQuery,
) -> list[RegionalSyncRunEntry]:
    return query.apply(store.list())


class RegionalSyncRunEntryFactor(Protocol):
    """One step of the regional sync run entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSyncRunEntry, value: float) -> float: ...


@dataclass
class CapRegionalSyncRunEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalSyncRunEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRegionalSyncRunEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSyncRunEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalSyncRunEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSyncRunEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSyncRunEntryStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: RegionalSyncRunEntry, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TitleRegionalSyncRunEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalSyncRunEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRegionalSyncRunEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalSyncRunEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalSyncRunEntryEngine:
    """Runs the regional sync run entry steps in order and keeps a trace of each."""

    steps: list[RegionalSyncRunEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalSyncRunEntry) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[RegionalSyncRunEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_sync_run_entry_engine() -> RegionalSyncRunEntryEngine:
    return RegionalSyncRunEntryEngine(
        steps=[CapRegionalSyncRunEntryAdjuster(cap=16312.0), RoundingRegionalSyncRunEntryAdjuster(step=0.05), PercentRegionalSyncRunEntryAdjuster(percent=-13.1), RegionalSyncRunEntryStartsAtOffsetAdjuster(weight=0.76), TitleRegionalSyncRunEntryAdjuster(factors={"retail": 1.13, "south": 1.35, "central": 1.18}), MinimumRegionalSyncRunEntryAdjuster(minimum=26.6)],
        trace=[],
        floor=2.3,
        ceiling=57286.5,
    )


@dataclass
class RegionalSyncRunEntryView:
    """How screens and exports show a regional sync run entry."""

    code_text: str
    title: str
    starts_at: str
    active_text: str
    accuracy: str
    model_id: str
    status_label: str


def to_regional_sync_run_entry_view(item: RegionalSyncRunEntry) -> RegionalSyncRunEntryView:
    return RegionalSyncRunEntryView(
        code_text=item.code,
        title=item.title,
        starts_at=str(item.starts_at),
        active_text=f"{item.active}",
        accuracy=format(item.accuracy, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_sync_run_entry_views(items: list[RegionalSyncRunEntry]) -> list[RegionalSyncRunEntryView]:
    views: list[RegionalSyncRunEntryView] = []
    for item in items:
        views.append(to_regional_sync_run_entry_view(item))
    return views


def sum_regional_sync_run_entry_view(view: RegionalSyncRunEntryView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_starts_at) + parsed_accuracy


@dataclass
class RegionalSyncRunEntryManager:
    """Moves regional sync run entries through their life cycle and keeps a journal of what it did."""

    store: RegionalSyncRunEntryStore
    validator: RegionalSyncRunEntryValidator
    clock: Clock
    journal: list[str]
    engine: RegionalSyncRunEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalSyncRunEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalSyncRunEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_sync_run_entry_manager(
    store: RegionalSyncRunEntryStore,
    clock: Clock,
) -> RegionalSyncRunEntryManager:
    return RegionalSyncRunEntryManager(
        store=store,
        validator=default_regional_sync_run_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_sync_run_entry_engine(),
    )


def probe_regional_sync_run_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-sync-run-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_sync_run_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_sync_run_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27494.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27494.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_sync_run_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_regional_backfill_reservations_for_entry(
    items: list[RegionalBackfillReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_regional_sync_run_entries_from_reservation(
    items: list[RegionalBackfillReservation],
) -> list[RegionalSyncRunEntry]:
    out: list[RegionalSyncRunEntry] = []
    for item in items:
        derived = new_regional_sync_run_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_regional_sync_run_entry(item: RegionalSyncRunEntry) -> str:
    return classify_batched_backfill_quota(item.effective_exposure())
