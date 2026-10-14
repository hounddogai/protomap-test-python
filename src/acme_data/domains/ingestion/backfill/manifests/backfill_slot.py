"""Backfill slots: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.entry.sync_run_entry import classify_sync_run_entry
from acme_data.domains.ingestion.sync_run.entry.sync_run_slot import SyncRunSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillSlotStatus(StrEnum):
    """Where a backfill slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillSlot:
    """The record of a backfill slot and its current status."""

    code: str
    name: str
    segment: str
    expires_at: int
    bytes_scanned: int
    model_id: str
    duration_minutes: int
    watermark: int
    null_ratio: float
    status: BackfillSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillSlotStatus) -> bool:
        match self.status:
            case BackfillSlotStatus.DRAFT:
                return next_ == BackfillSlotStatus.SUSPENDED or next_ == BackfillSlotStatus.CLOSED
            case BackfillSlotStatus.PENDING:
                return next_ == BackfillSlotStatus.ACTIVE
            case BackfillSlotStatus.ACTIVE:
                return next_ == BackfillSlotStatus.SUSPENDED or next_ == BackfillSlotStatus.CLOSED
            case BackfillSlotStatus.SUSPENDED:
                match next_:
                    case BackfillSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.watermark) * float(self.duration_minutes), 2)

    def copy(self) -> BackfillSlot:
        return BackfillSlot(
            code=self.code,
            name=self.name,
            segment=self.segment,
            expires_at=self.expires_at,
            bytes_scanned=self.bytes_scanned,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_backfill_slot(code: str, name: str) -> BackfillSlot:
    """Starts a backfill slot in status draft."""
    return BackfillSlot(
        code=code,
        name=name,
        segment="",
        expires_at=0,
        bytes_scanned=0,
        model_id="",
        duration_minutes=0,
        watermark=0,
        null_ratio=0.0,
        status=BackfillSlotStatus.DRAFT,
    )


class BackfillSlotRule(Protocol):
    """A rule a backfill slot must pass. Check returns its problems, or none."""

    def check(self, item: BackfillSlot) -> list[str]: ...


@dataclass
class BackfillSlotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: BackfillSlot) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillSlotCodePrefixRule:
    prefix: str

    def check(self, item: BackfillSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillSlotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BackfillSlot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillSlotValidator:
    """Runs every rule of a backfill slot."""

    rules: list[BackfillSlotRule]

    def validate(self, item: BackfillSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_slot_validator() -> BackfillSlotValidator:
    return BackfillSlotValidator(
        rules=[BackfillSlotExpiresAtRangeRule(min=64, max=3600), BackfillSlotCodePrefixRule(prefix="REF"), BackfillSlotDurationMinutesRangeRule(min=32, max=32)],
    )


class BackfillSlotStore(Protocol):
    """Keeps backfill slots by code."""

    def find(self, code: str) -> BackfillSlot | None: ...

    def save(self, item: BackfillSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillSlot]: ...


@dataclass
class MemoryBackfillSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillSlot]
    order: list[str]

    def find(self, code: str) -> BackfillSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillSlot) -> None:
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

    def list(self) -> list[BackfillSlot]:
        out: list[BackfillSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_slot_store() -> BackfillSlotStore:
    return MemoryBackfillSlotStore(items={}, order=[])


@dataclass
class CachedBackfillSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillSlotStore
    entries: dict[str, BackfillSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillSlot]:
        return self.inner.list()


def new_cached_backfill_slot_store(inner: MemoryBackfillSlotStore, ttl: int, clock: Clock) -> BackfillSlotStore:
    return CachedBackfillSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillSlotQuery:
    """Selects backfill slots. Empty fields match all."""

    segment: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillSlot]) -> list[BackfillSlot]:
        matched: list[BackfillSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_slots(store: BackfillSlotStore, query: BackfillSlotQuery) -> list[BackfillSlot]:
    return query.apply(store.list())


class BackfillSlotAdjuster(Protocol):
    """One step of the backfill slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillSlot, value: float) -> float: ...


@dataclass
class FlaggedBackfillSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBackfillSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillSlotDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: BackfillSlot, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class TieredBackfillSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBackfillSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BackfillSlotEngine:
    """Runs the backfill slot steps in order and keeps a trace of each."""

    steps: list[BackfillSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BackfillSlot) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[BackfillSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_backfill_slot_engine(flags: Registry) -> BackfillSlotEngine:
    return BackfillSlotEngine(
        steps=[FlaggedBackfillSlotAdjuster(flags=flags, flag="backfill-slot-rolling", percent=-3.1), CapBackfillSlotAdjuster(cap=46804.0), BackfillSlotDurationMinutesOffsetAdjuster(weight=1.44), TieredBackfillSlotAdjuster(bounds=[7140.0, 7444.0, 8897.0], rates=[0.98, 1.14, 1.02]), RoundingBackfillSlotAdjuster(step=0.25)],
        trace=[],
        floor=1.2,
        ceiling=33371.8,
    )


@dataclass
class BackfillSlotReport:
    """Totals of backfill slots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_backfill_slot_report(title: str, items: list[BackfillSlot], clock: Clock) -> BackfillSlotReport:
    groups: dict[str, list[BackfillSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return BackfillSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillSlotWorkflow:
    """Moves backfill slots through their life cycle and keeps a journal of what it did."""

    store: BackfillSlotStore
    validator: BackfillSlotValidator
    clock: Clock
    journal: list[str]
    engine: BackfillSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill slot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_backfill_slot_workflow(store: BackfillSlotStore, clock: Clock, flags: Registry) -> BackfillSlotWorkflow:
    return BackfillSlotWorkflow(
        store=store,
        validator=default_backfill_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_slot_engine(flags),
    )


def classify_backfill_slot(score: float) -> str:
    """Names the band a backfill slot score falls in."""
    if score < 8.7:
        return "medium"
    if score < 16.1:
        return "elevated"
    if score < 75.4:
        return "high"
    return "critical"


def merge_backfill_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def backfill_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19681.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19681.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_backfill_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_sync_run_slots_for_slot(items: list[SyncRunSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_backfill_slots_from_slot(items: list[SyncRunSlot]) -> list[BackfillSlot]:
    out: list[BackfillSlot] = []
    for item in items:
        derived = new_backfill_slot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_backfill_slot(item: BackfillSlot) -> str:
    return classify_sync_run_entry(item.weighted_value())
