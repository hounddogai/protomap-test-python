"""Steward exceptions: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardExceptionStatus(StrEnum):
    """Where a steward exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardException:
    """A steward exception as the steward team keeps it."""

    code: str
    name: str
    phone: str
    partition: str
    channel: str
    currency: str
    summary: str
    job_id: str
    active: bool
    score: float
    status: StewardExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardExceptionStatus) -> bool:
        match self.status:
            case StewardExceptionStatus.CREATED:
                return next_ == StewardExceptionStatus.VALIDATED or next_ == StewardExceptionStatus.PUBLISHED
            case StewardExceptionStatus.VALIDATED:
                return next_ == StewardExceptionStatus.RETIRED
            case StewardExceptionStatus.PUBLISHED:
                match next_:
                    case StewardExceptionStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward exception'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StewardException:
        return StewardException(
            code=self.code,
            name=self.name,
            phone=self.phone,
            partition=self.partition,
            channel=self.channel,
            currency=self.currency,
            summary=self.summary,
            job_id=self.job_id,
            active=self.active,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_exception(code: str, name: str) -> StewardException:
    """Starts a steward exception in status created."""
    return StewardException(
        code=code,
        name=name,
        phone="",
        partition="",
        channel="",
        currency="",
        summary="",
        job_id="",
        active=False,
        score=0.0,
        status=StewardExceptionStatus.CREATED,
    )


class StewardExceptionStore(Protocol):
    """Keeps steward exceptions by code."""

    def find(self, code: str) -> StewardException | None: ...

    def save(self, item: StewardException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardException]: ...


@dataclass
class MemoryStewardExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardException]
    order: list[str]

    def find(self, code: str) -> StewardException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardException) -> None:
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

    def list(self) -> list[StewardException]:
        out: list[StewardException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_exception_store() -> StewardExceptionStore:
    return MemoryStewardExceptionStore(items={}, order=[])


@dataclass
class CachedStewardExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardExceptionStore
    entries: dict[str, StewardException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardException]:
        return self.inner.list()


def new_cached_steward_exception_store(
    inner: MemoryStewardExceptionStore,
    ttl: int,
    clock: Clock,
) -> StewardExceptionStore:
    return CachedStewardExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardExceptionQuery:
    """Selects steward exceptions. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardException]) -> list[StewardException]:
        matched: list[StewardException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_exceptions(store: StewardExceptionStore, query: StewardExceptionQuery) -> list[StewardException]:
    return query.apply(store.list())


@dataclass
class StewardExceptionReport:
    """Totals of steward exceptions by channel."""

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


def build_steward_exception_report(
    title: str,
    items: list[StewardException],
    clock: Clock,
) -> StewardExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StewardExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def steward_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def steward_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_steward_exception_code(code: str) -> str:
    """Puts a steward exception code in its canonical SE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SE-"):
        return clean
    return f"SE-{clean.replace(' ', '-')}"
