"""Rolling expectation ledgers: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.entry.capped_quarantine_entry import (
    CappedQuarantineEntry,
    classify_capped_quarantine_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RollingExpectationLedgerStatus(StrEnum):
    """Where a rolling expectation ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingExpectationLedger:
    """One rolling expectation ledger, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    source: str
    job_id: str
    ends_at: int
    label: str
    sequence: int
    phone: str
    row_count: int
    active: bool
    status: RollingExpectationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExpectationLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingExpectationLedgerStatus) -> bool:
        match self.status:
            case RollingExpectationLedgerStatus.OPEN:
                return next_ == RollingExpectationLedgerStatus.RESOLVED
            case RollingExpectationLedgerStatus.IN_REVIEW:
                match next_:
                    case RollingExpectationLedgerStatus.RESOLVED | RollingExpectationLedgerStatus.REOPENED:
                        return True
                return False
            case RollingExpectationLedgerStatus.RESOLVED:
                return next_ == RollingExpectationLedgerStatus.REOPENED or next_ == RollingExpectationLedgerStatus.ARCHIVED
            case RollingExpectationLedgerStatus.REOPENED:
                match next_:
                    case RollingExpectationLedgerStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingExpectationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling expectation ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.row_count) * float(self.ends_at), 2)

    def copy(self) -> RollingExpectationLedger:
        return RollingExpectationLedger(
            code=self.code,
            title=self.title,
            tags=self.tags,
            source=self.source,
            job_id=self.job_id,
            ends_at=self.ends_at,
            label=self.label,
            sequence=self.sequence,
            phone=self.phone,
            row_count=self.row_count,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_expectation_ledger(code: str, title: str) -> RollingExpectationLedger:
    """Starts a rolling expectation ledger in status open."""
    return RollingExpectationLedger(
        code=code,
        title=title,
        tags=[],
        source="",
        job_id="",
        ends_at=0,
        label="",
        sequence=0,
        phone="",
        row_count=0,
        active=False,
        status=RollingExpectationLedgerStatus.OPEN,
    )


class RollingExpectationLedgerStore(Protocol):
    """Keeps rolling expectation ledgers by code."""

    def find(self, code: str) -> RollingExpectationLedger | None: ...

    def save(self, item: RollingExpectationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExpectationLedger]: ...


@dataclass
class MemoryRollingExpectationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExpectationLedger]
    order: list[str]

    def find(self, code: str) -> RollingExpectationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExpectationLedger) -> None:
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

    def list(self) -> list[RollingExpectationLedger]:
        out: list[RollingExpectationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_expectation_ledger_store() -> RollingExpectationLedgerStore:
    return MemoryRollingExpectationLedgerStore(items={}, order=[])


@dataclass
class CachedRollingExpectationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExpectationLedgerStore
    entries: dict[str, RollingExpectationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExpectationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExpectationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExpectationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExpectationLedger]:
        return self.inner.list()


def new_cached_rolling_expectation_ledger_store(
    inner: MemoryRollingExpectationLedgerStore,
    ttl: int,
    clock: Clock,
) -> RollingExpectationLedgerStore:
    return CachedRollingExpectationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingExpectationLedgerQuery:
    """Selects rolling expectation ledgers. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExpectationLedger) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExpectationLedger]) -> list[RollingExpectationLedger]:
        matched: list[RollingExpectationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_expectation_ledgers(
    store: RollingExpectationLedgerStore,
    query: RollingExpectationLedgerQuery,
) -> list[RollingExpectationLedger]:
    return query.apply(store.list())


class RollingExpectationLedgerFactor(Protocol):
    """One step of the rolling expectation ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExpectationLedger, value: float) -> float: ...


@dataclass
class TieredRollingExpectationLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExpectationLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingExpectationLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExpectationLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingExpectationLedgerEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RollingExpectationLedger, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumRollingExpectationLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingExpectationLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingExpectationLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExpectationLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingExpectationLedgerEngine:
    """Runs the rolling expectation ledger steps in order and keeps a trace of each."""

    steps: list[RollingExpectationLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingExpectationLedger) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RollingExpectationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_expectation_ledger_engine(flags: Registry) -> RollingExpectationLedgerEngine:
    return RollingExpectationLedgerEngine(
        steps=[TieredRollingExpectationLedgerAdjuster(bounds=[289.0, 2535.0, 4517.0, 9982.0], rates=[1.04, 1.14, 1.01, 1.04]), FlaggedRollingExpectationLedgerAdjuster(flags=flags, flag="rolling-expectation-ledger-global", percent=-8.5), RollingExpectationLedgerEndsAtOffsetAdjuster(weight=0.55), MinimumRollingExpectationLedgerAdjuster(minimum=6.7), PercentRollingExpectationLedgerAdjuster(percent=-21.1)],
        trace=[],
        floor=3.0,
        ceiling=31289.9,
    )


@dataclass
class RollingExpectationLedgerView:
    """How screens and exports show a rolling expectation ledger."""

    code_text: str
    title_text: str
    source_text: str
    job_id: str
    ends_at_text: str
    label_text: str
    sequence: str
    phone: str
    row_count: str
    active: str
    status_label: str


def to_rolling_expectation_ledger_view(item: RollingExpectationLedger) -> RollingExpectationLedgerView:
    return RollingExpectationLedgerView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        source_text=item.source,
        job_id=item.job_id,
        ends_at_text=str(item.ends_at),
        label_text=item.label,
        sequence=str(item.sequence),
        phone=item.phone,
        row_count=str(item.row_count),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_expectation_ledger_views(
    items: list[RollingExpectationLedger],
) -> list[RollingExpectationLedgerView]:
    views: list[RollingExpectationLedgerView] = []
    for item in items:
        views.append(to_rolling_expectation_ledger_view(item))
    return views


def sum_rolling_expectation_ledger_view(view: RollingExpectationLedgerView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_sequence = int(view.sequence)
    parsed_row_count = int(view.row_count)
    return float(parsed_ends_at) + float(parsed_sequence) + float(parsed_row_count)


def rolling_expectation_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rolling_expectation_ledger_code(code: str) -> str:
    """Puts a rolling expectation ledger code in its canonical REL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REL-"):
        return clean
    return f"REL-{clean.replace(' ', '-')}"


def summarize_capped_quarantine_entries_for_ledger(items: list[CappedQuarantineEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rolling_expectation_ledgers_from_entry(
    items: list[CappedQuarantineEntry],
) -> list[RollingExpectationLedger]:
    out: list[RollingExpectationLedger] = []
    for item in items:
        derived = new_rolling_expectation_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_rolling_expectation_ledger(item: RollingExpectationLedger) -> str:
    return classify_capped_quarantine_entry(item.effective_total())
