"""Pending backfill records: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingBackfillRecordStatus(StrEnum):
    """Where a pending backfill record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingBackfillRecord:
    """The record of a pending backfill record and its current status."""

    code: str
    label: str
    expires_at: int
    ends_at: int
    segment: str
    unit: str
    status: PendingBackfillRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingBackfillRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingBackfillRecordStatus) -> bool:
        match self.status:
            case PendingBackfillRecordStatus.PROPOSED:
                match next_:
                    case PendingBackfillRecordStatus.APPROVED | PendingBackfillRecordStatus.REJECTED:
                        return True
                return False
            case PendingBackfillRecordStatus.APPROVED:
                match next_:
                    case PendingBackfillRecordStatus.REJECTED | PendingBackfillRecordStatus.WITHDRAWN:
                        return True
                return False
            case PendingBackfillRecordStatus.REJECTED:
                return next_ == PendingBackfillRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingBackfillRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending backfill record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) * float(self.ends_at), 2)

    def copy(self) -> PendingBackfillRecord:
        return PendingBackfillRecord(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            ends_at=self.ends_at,
            segment=self.segment,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_backfill_record(code: str, label: str) -> PendingBackfillRecord:
    """Starts a pending backfill record in status proposed."""
    return PendingBackfillRecord(
        code=code,
        label=label,
        expires_at=0,
        ends_at=0,
        segment="",
        unit="",
        status=PendingBackfillRecordStatus.PROPOSED,
    )


class PendingBackfillRecordRule(Protocol):
    """A rule a pending backfill record must pass. Check returns its problems, or none."""

    def check(self, item: PendingBackfillRecord) -> list[str]: ...


@dataclass
class PendingBackfillRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingBackfillRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class PendingBackfillRecordCodePrefixRule:
    prefix: str

    def check(self, item: PendingBackfillRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingBackfillRecordLabelLengthRule:
    max_length: int

    def check(self, item: PendingBackfillRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingBackfillRecordValidator:
    """Runs every rule of a pending backfill record."""

    rules: list[PendingBackfillRecordRule]

    def validate(self, item: PendingBackfillRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingBackfillRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingBackfillRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_backfill_record_validator() -> PendingBackfillRecordValidator:
    return PendingBackfillRecordValidator(
        rules=[PendingBackfillRecordAllowedCodeRule(allowed=["fallback", "global"]), PendingBackfillRecordCodePrefixRule(prefix="Q"), PendingBackfillRecordLabelLengthRule(max_length=3600)],
    )


class PendingBackfillRecordStore(Protocol):
    """Keeps pending backfill records by code."""

    def find(self, code: str) -> PendingBackfillRecord | None: ...

    def save(self, item: PendingBackfillRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingBackfillRecord]: ...


@dataclass
class MemoryPendingBackfillRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingBackfillRecord]
    order: list[str]

    def find(self, code: str) -> PendingBackfillRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingBackfillRecord) -> None:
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

    def list(self) -> list[PendingBackfillRecord]:
        out: list[PendingBackfillRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_backfill_record_store() -> PendingBackfillRecordStore:
    return MemoryPendingBackfillRecordStore(items={}, order=[])


@dataclass
class CachedPendingBackfillRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingBackfillRecordStore
    entries: dict[str, PendingBackfillRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingBackfillRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingBackfillRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingBackfillRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingBackfillRecord]:
        return self.inner.list()


def new_cached_pending_backfill_record_store(
    inner: MemoryPendingBackfillRecordStore,
    ttl: int,
    clock: Clock,
) -> PendingBackfillRecordStore:
    return CachedPendingBackfillRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingBackfillRecordQuery:
    """Selects pending backfill records. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingBackfillRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingBackfillRecord]) -> list[PendingBackfillRecord]:
        matched: list[PendingBackfillRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_backfill_records(
    store: PendingBackfillRecordStore,
    query: PendingBackfillRecordQuery,
) -> list[PendingBackfillRecord]:
    return query.apply(store.list())


class PendingBackfillRecordModifier(Protocol):
    """One step of the pending backfill record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingBackfillRecord, value: float) -> float: ...


@dataclass
class SegmentPendingBackfillRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PendingBackfillRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingBackfillRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingBackfillRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingBackfillRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingBackfillRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingBackfillRecordExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: PendingBackfillRecord, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class PendingBackfillRecordEngine:
    """Runs the pending backfill record steps in order and keeps a trace of each."""

    steps: list[PendingBackfillRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingBackfillRecord) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingBackfillRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_backfill_record_engine() -> PendingBackfillRecordEngine:
    return PendingBackfillRecordEngine(
        steps=[SegmentPendingBackfillRecordAdjuster(factors={"retail": 1.3, "west": 1.37, "central": 0.99}), MinimumPendingBackfillRecordAdjuster(minimum=20.5), TieredPendingBackfillRecordAdjuster(bounds=[2633.0, 6586.0, 7696.0], rates=[0.98, 0.84, 0.97]), PendingBackfillRecordExpiresAtOffsetAdjuster(weight=1.23)],
        trace=[],
        floor=3.8,
        ceiling=78219.6,
    )


@dataclass
class PendingBackfillRecordView:
    """How screens and exports show a pending backfill record."""

    code: str
    label: str
    expires_at_text: str
    ends_at: str
    segment: str
    unit: str
    status_label: str


def to_pending_backfill_record_view(item: PendingBackfillRecord) -> PendingBackfillRecordView:
    return PendingBackfillRecordView(
        code=truncate(item.code, 80),
        label=item.label,
        expires_at_text=str(item.expires_at),
        ends_at=str(item.ends_at),
        segment=item.segment,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_pending_backfill_record_views(items: list[PendingBackfillRecord]) -> list[PendingBackfillRecordView]:
    views: list[PendingBackfillRecordView] = []
    for item in items:
        views.append(to_pending_backfill_record_view(item))
    return views


def sum_pending_backfill_record_view(view: PendingBackfillRecordView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_expires_at) + float(parsed_ends_at)


@dataclass
class PendingBackfillRecordWorkflow:
    """Moves pending backfill records through their life cycle and keeps a journal of what it did."""

    store: PendingBackfillRecordStore
    validator: PendingBackfillRecordValidator
    clock: Clock
    journal: list[str]
    engine: PendingBackfillRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending backfill record {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingBackfillRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending backfill record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingBackfillRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending backfill record {code} not found")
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


def new_pending_backfill_record_workflow(
    store: PendingBackfillRecordStore,
    clock: Clock,
) -> PendingBackfillRecordWorkflow:
    return PendingBackfillRecordWorkflow(
        store=store,
        validator=default_pending_backfill_record_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_backfill_record_engine(),
    )


def pending_backfill_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_backfill_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88369.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88369.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_backfill_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
