"""Batched profile records: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.cycle.capped_profile_cycle import CappedProfileCycle
from acme_data.domains.quality.profile.cycle.profile_notice import profile_notice_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedProfileRecordStatus(StrEnum):
    """Where a batched profile record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedProfileRecord:
    """The record of a batched profile record and its current status."""

    code: str
    title: str
    attributes: dict[str, str]
    starts_at: int
    label: str
    sequence: int
    status: BatchedProfileRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedProfileRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedProfileRecordStatus) -> bool:
        match self.status:
            case BatchedProfileRecordStatus.CREATED:
                return next_ == BatchedProfileRecordStatus.PUBLISHED
            case BatchedProfileRecordStatus.VALIDATED:
                return next_ == BatchedProfileRecordStatus.RETIRED
            case BatchedProfileRecordStatus.PUBLISHED:
                return next_ == BatchedProfileRecordStatus.RETIRED
        return False

    def move_to(self, next_: BatchedProfileRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched profile record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.starts_at) - float(self.sequence), 2)

    def copy(self) -> BatchedProfileRecord:
        return BatchedProfileRecord(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            starts_at=self.starts_at,
            label=self.label,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_profile_record(code: str, title: str) -> BatchedProfileRecord:
    """Starts a batched profile record in status created."""
    return BatchedProfileRecord(
        code=code,
        title=title,
        attributes={},
        starts_at=0,
        label="",
        sequence=0,
        status=BatchedProfileRecordStatus.CREATED,
    )


class BatchedProfileRecordStore(Protocol):
    """Keeps batched profile records by code."""

    def find(self, code: str) -> BatchedProfileRecord | None: ...

    def save(self, item: BatchedProfileRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedProfileRecord]: ...


@dataclass
class MemoryBatchedProfileRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedProfileRecord]
    order: list[str]

    def find(self, code: str) -> BatchedProfileRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedProfileRecord) -> None:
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

    def list(self) -> list[BatchedProfileRecord]:
        out: list[BatchedProfileRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_profile_record_store() -> BatchedProfileRecordStore:
    return MemoryBatchedProfileRecordStore(items={}, order=[])


@dataclass
class CachedBatchedProfileRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedProfileRecordStore
    entries: dict[str, BatchedProfileRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedProfileRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedProfileRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedProfileRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedProfileRecord]:
        return self.inner.list()


def new_cached_batched_profile_record_store(
    inner: MemoryBatchedProfileRecordStore,
    ttl: int,
    clock: Clock,
) -> BatchedProfileRecordStore:
    return CachedBatchedProfileRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedProfileRecordQuery:
    """Selects batched profile records. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedProfileRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedProfileRecord]) -> list[BatchedProfileRecord]:
        matched: list[BatchedProfileRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_profile_records(
    store: BatchedProfileRecordStore,
    query: BatchedProfileRecordQuery,
) -> list[BatchedProfileRecord]:
    return query.apply(store.list())


class BatchedProfileRecordAdjuster(Protocol):
    """One step of the batched profile record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedProfileRecord, value: float) -> float: ...


@dataclass
class FlaggedBatchedProfileRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedProfileRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedProfileRecordStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: BatchedProfileRecord, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TitleBatchedProfileRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedProfileRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedProfileRecordEngine:
    """Runs the batched profile record steps in order and keeps a trace of each."""

    steps: list[BatchedProfileRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedProfileRecord) -> float:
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

    def evaluate_all(self, items: list[BatchedProfileRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_profile_record_engine(flags: Registry) -> BatchedProfileRecordEngine:
    return BatchedProfileRecordEngine(
        steps=[FlaggedBatchedProfileRecordAdjuster(flags=flags, flag="batched-profile-record-fallback", percent=-6.2), BatchedProfileRecordStartsAtOffsetAdjuster(weight=0.98), TitleBatchedProfileRecordAdjuster(factors={"online": 1.13})],
        trace=[],
        floor=4.5,
        ceiling=16298.8,
    )


@dataclass
class BatchedProfileRecordView:
    """How screens and exports show a batched profile record."""

    code: str
    title_text: str
    starts_at_text: str
    label: str
    sequence: str
    status_label: str


def to_batched_profile_record_view(item: BatchedProfileRecord) -> BatchedProfileRecordView:
    return BatchedProfileRecordView(
        code=item.code,
        title_text=item.title,
        starts_at_text=str(item.starts_at),
        label=truncate(item.label, 80),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_batched_profile_record_views(items: list[BatchedProfileRecord]) -> list[BatchedProfileRecordView]:
    views: list[BatchedProfileRecordView] = []
    for item in items:
        views.append(to_batched_profile_record_view(item))
    return views


def sum_batched_profile_record_view(view: BatchedProfileRecordView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_sequence = int(view.sequence)
    return float(parsed_starts_at) + float(parsed_sequence)


@dataclass
class BatchedProfileRecordReport:
    """Totals of batched profile records by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_batched_profile_record_report(
    title: str,
    items: list[BatchedProfileRecord],
    clock: Clock,
) -> BatchedProfileRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedProfileRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_profile_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_profile_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-profile-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_profile_record_code(code: str) -> str:
    """Puts a batched profile record code in its canonical BPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BPR-"):
        return clean
    return f"BPR-{clean.replace(' ', '-')}"


def batched_profile_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_capped_profile_cycles_for_record(items: list[CappedProfileCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_batched_profile_records_from_cycle(items: list[CappedProfileCycle]) -> list[BatchedProfileRecord]:
    out: list[BatchedProfileRecord] = []
    for item in items:
        derived = new_batched_profile_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_batched_profile_record(item: BatchedProfileRecord) -> float:
    return profile_notice_weight(7, True)
