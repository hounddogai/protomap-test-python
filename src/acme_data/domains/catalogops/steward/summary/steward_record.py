"""Steward records: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardRecordStatus(StrEnum):
    """Where a steward record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StewardRecord:
    """One steward record, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    partition: str
    currency: str
    minimum: float
    contact_email: str
    timezone: str
    weight: float
    discount: float
    status: StewardRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StewardRecordStatus) -> bool:
        match self.status:
            case StewardRecordStatus.NEW:
                return next_ == StewardRecordStatus.RUNNING or next_ == StewardRecordStatus.DONE
            case StewardRecordStatus.QUEUED:
                match next_:
                    case StewardRecordStatus.DONE:
                        return True
                return False
            case StewardRecordStatus.RUNNING:
                match next_:
                    case StewardRecordStatus.FAILED:
                        return True
                return False
            case StewardRecordStatus.DONE:
                return next_ == StewardRecordStatus.FAILED
        return False

    def move_to(self, next_: StewardRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(self.minimum * self.weight, 2)

    def copy(self) -> StewardRecord:
        return StewardRecord(
            code=self.code,
            label=self.label,
            phone=self.phone,
            partition=self.partition,
            currency=self.currency,
            minimum=self.minimum,
            contact_email=self.contact_email,
            timezone=self.timezone,
            weight=self.weight,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_record(code: str, label: str) -> StewardRecord:
    """Starts a steward record in status new."""
    return StewardRecord(
        code=code,
        label=label,
        phone="",
        partition="",
        currency="",
        minimum=0.0,
        contact_email="",
        timezone="",
        weight=0.0,
        discount=0.0,
        status=StewardRecordStatus.NEW,
    )


class StewardRecordStore(Protocol):
    """Keeps steward records by code."""

    def find(self, code: str) -> StewardRecord | None: ...

    def save(self, item: StewardRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardRecord]: ...


@dataclass
class MemoryStewardRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardRecord]
    order: list[str]

    def find(self, code: str) -> StewardRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardRecord) -> None:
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

    def list(self) -> list[StewardRecord]:
        out: list[StewardRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_record_store() -> StewardRecordStore:
    return MemoryStewardRecordStore(items={}, order=[])


@dataclass
class CachedStewardRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardRecordStore
    entries: dict[str, StewardRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardRecord]:
        return self.inner.list()


def new_cached_steward_record_store(inner: MemoryStewardRecordStore, ttl: int, clock: Clock) -> StewardRecordStore:
    return CachedStewardRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardRecordQuery:
    """Selects steward records. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardRecord]) -> list[StewardRecord]:
        matched: list[StewardRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_records(store: StewardRecordStore, query: StewardRecordQuery) -> list[StewardRecord]:
    return query.apply(store.list())


@dataclass
class StewardRecordReport:
    """Totals of steward records by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_steward_record_report(title: str, items: list[StewardRecord], clock: Clock) -> StewardRecordReport:
    groups: dict[str, list[StewardRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StewardRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return StewardRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_steward_record_code(code: str) -> str:
    """Puts a steward record code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def probe_steward_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def steward_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64899.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64899.0:
            break
        spent += amount
        accepted += 1
    return accepted


def steward_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
