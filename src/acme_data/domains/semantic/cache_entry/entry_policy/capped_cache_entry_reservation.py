"""Capped cache entry reservations: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCacheEntryReservationStatus(StrEnum):
    """Where a capped cache entry reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedCacheEntryReservation:
    """A capped cache entry reservation. Its code is unique within a tenant."""

    code: str
    name: str
    rate: float
    ends_at: int
    segment: str
    partition: str
    dataset_id: str
    checksum: str
    status: CappedCacheEntryReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCacheEntryReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCacheEntryReservationStatus) -> bool:
        match self.status:
            case CappedCacheEntryReservationStatus.REQUESTED:
                return next_ == CappedCacheEntryReservationStatus.GRANTED or next_ == CappedCacheEntryReservationStatus.REVOKED
            case CappedCacheEntryReservationStatus.GRANTED:
                return next_ == CappedCacheEntryReservationStatus.EXPIRED
            case CappedCacheEntryReservationStatus.REVOKED:
                match next_:
                    case CappedCacheEntryReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCacheEntryReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cache entry reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'capped cache entry reservation'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.rate - float(self.ends_at), 2)

    def copy(self) -> CappedCacheEntryReservation:
        return CappedCacheEntryReservation(
            code=self.code,
            name=self.name,
            rate=self.rate,
            ends_at=self.ends_at,
            segment=self.segment,
            partition=self.partition,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_cache_entry_reservation(code: str, name: str) -> CappedCacheEntryReservation:
    """Starts a capped cache entry reservation in status requested."""
    return CappedCacheEntryReservation(
        code=code,
        name=name,
        rate=0.0,
        ends_at=0,
        segment="",
        partition="",
        dataset_id="",
        checksum="",
        status=CappedCacheEntryReservationStatus.REQUESTED,
    )


class CappedCacheEntryReservationRule(Protocol):
    """A rule a capped cache entry reservation must pass. Check returns its problems, or none."""

    def check(self, item: CappedCacheEntryReservation) -> list[str]: ...


@dataclass
class CappedCacheEntryReservationPartitionLengthRule:
    max_length: int

    def check(self, item: CappedCacheEntryReservation) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCacheEntryReservationRequiredSegmentRule:
    message: str

    def check(self, item: CappedCacheEntryReservation) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCacheEntryReservationNameLengthRule:
    max_length: int

    def check(self, item: CappedCacheEntryReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCacheEntryReservationAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: CappedCacheEntryReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is inconsistent"]
        return []


@dataclass
class CappedCacheEntryReservationCodeLengthRule:
    max_length: int

    def check(self, item: CappedCacheEntryReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCacheEntryReservationCodePrefixRule:
    prefix: str

    def check(self, item: CappedCacheEntryReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCacheEntryReservationValidator:
    """Runs every rule of a capped cache entry reservation."""

    rules: list[CappedCacheEntryReservationRule]

    def validate(self, item: CappedCacheEntryReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCacheEntryReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCacheEntryReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cache_entry_reservation_validator() -> CappedCacheEntryReservationValidator:
    return CappedCacheEntryReservationValidator(
        rules=[CappedCacheEntryReservationPartitionLengthRule(max_length=1000), CappedCacheEntryReservationRequiredSegmentRule(message="capped cache entry reservation needs an entry"), CappedCacheEntryReservationNameLengthRule(max_length=16), CappedCacheEntryReservationAllowedSegmentRule(allowed=["pending", "pending"]), CappedCacheEntryReservationCodeLengthRule(max_length=86400), CappedCacheEntryReservationCodePrefixRule(prefix="REF")],
    )


class CappedCacheEntryReservationStore(Protocol):
    """Keeps capped cache entry reservations by code."""

    def find(self, code: str) -> CappedCacheEntryReservation | None: ...

    def save(self, item: CappedCacheEntryReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCacheEntryReservation]: ...


@dataclass
class MemoryCappedCacheEntryReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCacheEntryReservation]
    order: list[str]

    def find(self, code: str) -> CappedCacheEntryReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCacheEntryReservation) -> None:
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

    def list(self) -> list[CappedCacheEntryReservation]:
        out: list[CappedCacheEntryReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cache_entry_reservation_store() -> CappedCacheEntryReservationStore:
    return MemoryCappedCacheEntryReservationStore(items={}, order=[])


@dataclass
class CachedCappedCacheEntryReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCacheEntryReservationStore
    entries: dict[str, CappedCacheEntryReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCacheEntryReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCacheEntryReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCacheEntryReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCacheEntryReservation]:
        return self.inner.list()


def new_cached_capped_cache_entry_reservation_store(
    inner: MemoryCappedCacheEntryReservationStore,
    ttl: int,
    clock: Clock,
) -> CappedCacheEntryReservationStore:
    return CachedCappedCacheEntryReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCacheEntryReservationQuery:
    """Selects capped cache entry reservations. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCacheEntryReservation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCacheEntryReservation]) -> list[CappedCacheEntryReservation]:
        matched: list[CappedCacheEntryReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cache_entry_reservations(
    store: CappedCacheEntryReservationStore,
    query: CappedCacheEntryReservationQuery,
) -> list[CappedCacheEntryReservation]:
    return query.apply(store.list())


@dataclass
class CappedCacheEntryReservationView:
    """How screens and exports show a capped cache entry reservation."""

    code_text: str
    name_text: str
    rate: str
    ends_at: str
    segment_text: str
    partition: str
    dataset_id: str
    checksum: str
    status_label: str


def to_capped_cache_entry_reservation_view(item: CappedCacheEntryReservation) -> CappedCacheEntryReservationView:
    return CappedCacheEntryReservationView(
        code_text=item.code,
        name_text=item.name,
        rate=format(item.rate, ".2f"),
        ends_at=str(item.ends_at),
        segment_text=item.segment,
        partition=item.partition,
        dataset_id=item.dataset_id,
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_capped_cache_entry_reservation_views(
    items: list[CappedCacheEntryReservation],
) -> list[CappedCacheEntryReservationView]:
    views: list[CappedCacheEntryReservationView] = []
    for item in items:
        views.append(to_capped_cache_entry_reservation_view(item))
    return views


def sum_capped_cache_entry_reservation_view(view: CappedCacheEntryReservationView) -> float:
    parsed_rate = float(view.rate)
    parsed_ends_at = int(view.ends_at)
    return parsed_rate + float(parsed_ends_at)


@dataclass
class CappedCacheEntryReservationReport:
    """Totals of capped cache entry reservations by segment."""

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


def build_capped_cache_entry_reservation_report(
    title: str,
    items: list[CappedCacheEntryReservation],
    clock: Clock,
) -> CappedCacheEntryReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedCacheEntryReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedCacheEntryReservationManager:
    """Moves capped cache entry reservations through their life cycle and keeps a journal of what it did."""

    store: CappedCacheEntryReservationStore
    validator: CappedCacheEntryReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cache entry reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCacheEntryReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cache entry reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCacheEntryReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_capped_cache_entry_reservation_manager(
    store: CappedCacheEntryReservationStore,
    clock: Clock,
) -> CappedCacheEntryReservationManager:
    return CappedCacheEntryReservationManager(
        store=store,
        validator=default_capped_cache_entry_reservation_validator(),
        clock=clock,
        journal=[],
    )


def capped_cache_entry_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4722.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4722.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_cache_entry_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_capped_cache_entry_reservation(score: float) -> str:
    """Names the band a capped cache entry reservation score falls in."""
    if score < 8.3:
        return "low"
    if score < 54.7:
        return "elevated"
    if score < 55.9:
        return "ok"
    return "critical"


def normalize_capped_cache_entry_reservation_code(code: str) -> str:
    """Puts a capped cache entry reservation code in its canonical CCER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCER-"):
        return clean
    return f"CCER-{clean.replace(' ', '-')}"
