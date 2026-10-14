"""Adaptive consumer lag records: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.milestone.capped_dead_letter_policy import CappedDeadLetterPolicy
from acme_data.domains.streaming.dead_letter.milestone.scheduled_dead_letter_audit import (
    normalize_scheduled_dead_letter_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveConsumerLagRecordStatus(StrEnum):
    """Where a adaptive consumer lag record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveConsumerLagRecord:
    """One adaptive consumer lag record, with what the planners need to act on it."""

    code: str
    label: str
    checksum: str
    capacity: int
    watermark: int
    column: str
    margin: float
    threshold: float
    status: AdaptiveConsumerLagRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsumerLagRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsumerLagRecordStatus) -> bool:
        match self.status:
            case AdaptiveConsumerLagRecordStatus.REQUESTED:
                return next_ == AdaptiveConsumerLagRecordStatus.REVOKED or next_ == AdaptiveConsumerLagRecordStatus.EXPIRED
            case AdaptiveConsumerLagRecordStatus.GRANTED:
                return next_ == AdaptiveConsumerLagRecordStatus.REVOKED or next_ == AdaptiveConsumerLagRecordStatus.EXPIRED
            case AdaptiveConsumerLagRecordStatus.REVOKED:
                match next_:
                    case AdaptiveConsumerLagRecordStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConsumerLagRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consumer lag record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(self.threshold + float(self.watermark), 2)

    def copy(self) -> AdaptiveConsumerLagRecord:
        return AdaptiveConsumerLagRecord(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            capacity=self.capacity,
            watermark=self.watermark,
            column=self.column,
            margin=self.margin,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_consumer_lag_record(code: str, label: str) -> AdaptiveConsumerLagRecord:
    """Starts a adaptive consumer lag record in status requested."""
    return AdaptiveConsumerLagRecord(
        code=code,
        label=label,
        checksum="",
        capacity=0,
        watermark=0,
        column="",
        margin=0.0,
        threshold=0.0,
        status=AdaptiveConsumerLagRecordStatus.REQUESTED,
    )


class AdaptiveConsumerLagRecordStore(Protocol):
    """Keeps adaptive consumer lag records by code."""

    def find(self, code: str) -> AdaptiveConsumerLagRecord | None: ...

    def save(self, item: AdaptiveConsumerLagRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveConsumerLagRecord]: ...


@dataclass
class MemoryAdaptiveConsumerLagRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveConsumerLagRecord]
    order: list[str]

    def find(self, code: str) -> AdaptiveConsumerLagRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveConsumerLagRecord) -> None:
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

    def list(self) -> list[AdaptiveConsumerLagRecord]:
        out: list[AdaptiveConsumerLagRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_consumer_lag_record_store() -> AdaptiveConsumerLagRecordStore:
    return MemoryAdaptiveConsumerLagRecordStore(items={}, order=[])


@dataclass
class CachedAdaptiveConsumerLagRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveConsumerLagRecordStore
    entries: dict[str, AdaptiveConsumerLagRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveConsumerLagRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveConsumerLagRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveConsumerLagRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveConsumerLagRecord]:
        return self.inner.list()


def new_cached_adaptive_consumer_lag_record_store(
    inner: MemoryAdaptiveConsumerLagRecordStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveConsumerLagRecordStore:
    return CachedAdaptiveConsumerLagRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveConsumerLagRecordQuery:
    """Selects adaptive consumer lag records. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveConsumerLagRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveConsumerLagRecord]) -> list[AdaptiveConsumerLagRecord]:
        matched: list[AdaptiveConsumerLagRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_consumer_lag_records(
    store: AdaptiveConsumerLagRecordStore,
    query: AdaptiveConsumerLagRecordQuery,
) -> list[AdaptiveConsumerLagRecord]:
    return query.apply(store.list())


class AdaptiveConsumerLagRecordFactor(Protocol):
    """One step of the adaptive consumer lag record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConsumerLagRecord, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveConsumerLagRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveConsumerLagRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveConsumerLagRecordMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: AdaptiveConsumerLagRecord, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapAdaptiveConsumerLagRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveConsumerLagRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveConsumerLagRecordEngine:
    """Runs the adaptive consumer lag record steps in order and keeps a trace of each."""

    steps: list[AdaptiveConsumerLagRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveConsumerLagRecord) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveConsumerLagRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_consumer_lag_record_engine(flags: Registry) -> AdaptiveConsumerLagRecordEngine:
    return AdaptiveConsumerLagRecordEngine(
        steps=[FlaggedAdaptiveConsumerLagRecordAdjuster(flags=flags, flag="adaptive-consumer-lag-record-lenient", percent=-7.3), AdaptiveConsumerLagRecordMarginOffsetAdjuster(weight=1.87), CapAdaptiveConsumerLagRecordAdjuster(cap=16559.0)],
        trace=[],
        floor=3.7,
        ceiling=17549.8,
    )


@dataclass
class AdaptiveConsumerLagRecordView:
    """How screens and exports show a adaptive consumer lag record."""

    code: str
    label: str
    checksum: str
    capacity: str
    watermark: str
    column: str
    margin: str
    threshold_text: str
    status_label: str


def to_adaptive_consumer_lag_record_view(item: AdaptiveConsumerLagRecord) -> AdaptiveConsumerLagRecordView:
    return AdaptiveConsumerLagRecordView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 120),
        checksum=item.checksum,
        capacity=str(item.capacity),
        watermark=str(item.watermark),
        column=item.column,
        margin=format(item.margin, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_consumer_lag_record_views(
    items: list[AdaptiveConsumerLagRecord],
) -> list[AdaptiveConsumerLagRecordView]:
    views: list[AdaptiveConsumerLagRecordView] = []
    for item in items:
        views.append(to_adaptive_consumer_lag_record_view(item))
    return views


def sum_adaptive_consumer_lag_record_view(view: AdaptiveConsumerLagRecordView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_watermark = int(view.watermark)
    parsed_margin = float(view.margin)
    return float(parsed_capacity) + float(parsed_watermark) + parsed_margin


def probe_adaptive_consumer_lag_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-consumer-lag-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_consumer_lag_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_dead_letter_policies_for_record(items: list[CappedDeadLetterPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_adaptive_consumer_lag_records_from_policy(
    items: list[CappedDeadLetterPolicy],
) -> list[AdaptiveConsumerLagRecord]:
    out: list[AdaptiveConsumerLagRecord] = []
    for item in items:
        derived = new_adaptive_consumer_lag_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_adaptive_consumer_lag_record(item: AdaptiveConsumerLagRecord) -> str:
    return normalize_scheduled_dead_letter_audit_code(item.code)
