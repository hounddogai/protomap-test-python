"""Purpose entries: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeEntryStatus(StrEnum):
    """Where a purpose entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PurposeEntry:
    """One purpose entry, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    model_id: str
    timezone: str
    bytes_scanned: int
    watermark: int
    sample_rate: float
    version: int
    unit: str
    drift: float
    status: PurposeEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PurposeEntryStatus) -> bool:
        match self.status:
            case PurposeEntryStatus.NEW:
                match next_:
                    case PurposeEntryStatus.DONE:
                        return True
                return False
            case PurposeEntryStatus.QUEUED:
                return next_ == PurposeEntryStatus.RUNNING or next_ == PurposeEntryStatus.FAILED
            case PurposeEntryStatus.RUNNING:
                return next_ == PurposeEntryStatus.DONE or next_ == PurposeEntryStatus.FAILED
            case PurposeEntryStatus.DONE:
                match next_:
                    case PurposeEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.version) + self.drift, 2)

    def copy(self) -> PurposeEntry:
        return PurposeEntry(
            code=self.code,
            title=self.title,
            channel=self.channel,
            model_id=self.model_id,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            watermark=self.watermark,
            sample_rate=self.sample_rate,
            version=self.version,
            unit=self.unit,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_purpose_entry(code: str, title: str) -> PurposeEntry:
    """Starts a purpose entry in status new."""
    return PurposeEntry(
        code=code,
        title=title,
        channel="",
        model_id="",
        timezone="",
        bytes_scanned=0,
        watermark=0,
        sample_rate=0.0,
        version=0,
        unit="",
        drift=0.0,
        status=PurposeEntryStatus.NEW,
    )


class PurposeEntryStore(Protocol):
    """Keeps purpose entries by code."""

    def find(self, code: str) -> PurposeEntry | None: ...

    def save(self, item: PurposeEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeEntry]: ...


@dataclass
class MemoryPurposeEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeEntry]
    order: list[str]

    def find(self, code: str) -> PurposeEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeEntry) -> None:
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

    def list(self) -> list[PurposeEntry]:
        out: list[PurposeEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_entry_store() -> PurposeEntryStore:
    return MemoryPurposeEntryStore(items={}, order=[])


@dataclass
class CachedPurposeEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeEntryStore
    entries: dict[str, PurposeEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeEntry]:
        return self.inner.list()


def new_cached_purpose_entry_store(inner: MemoryPurposeEntryStore, ttl: int, clock: Clock) -> PurposeEntryStore:
    return CachedPurposeEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeEntryQuery:
    """Selects purpose entries. Empty fields match all."""

    channel: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeEntry) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeEntry]) -> list[PurposeEntry]:
        matched: list[PurposeEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_entries(store: PurposeEntryStore, query: PurposeEntryQuery) -> list[PurposeEntry]:
    return query.apply(store.list())


@dataclass
class PurposeEntryReport:
    """Totals of purpose entries by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_purpose_entry_report(title: str, items: list[PurposeEntry], clock: Clock) -> PurposeEntryReport:
    groups: dict[str, list[PurposeEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return PurposeEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def purpose_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_purpose_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_purpose_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def purpose_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
