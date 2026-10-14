"""Cache entry reservations: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.exception.global_view_cycle import classify_global_view_cycle
from acme_data.domains.semantic.view.exception.tiered_view_exception import TieredViewException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class CacheEntryReservationStatus(StrEnum):
    """Where a cache entry reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryReservation:
    """The record of a cache entry reservation and its current status."""

    code: str
    label: str
    description: str
    phone: str
    priority: int
    score: float
    archived: bool
    partition: str
    status: CacheEntryReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryReservationStatus) -> bool:
        match self.status:
            case CacheEntryReservationStatus.CREATED:
                match next_:
                    case CacheEntryReservationStatus.VALIDATED | CacheEntryReservationStatus.PUBLISHED:
                        return True
                return False
            case CacheEntryReservationStatus.VALIDATED:
                match next_:
                    case CacheEntryReservationStatus.PUBLISHED | CacheEntryReservationStatus.RETIRED:
                        return True
                return False
            case CacheEntryReservationStatus.PUBLISHED:
                match next_:
                    case CacheEntryReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'cache entry reservation'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.priority) * self.score, 2)

    def copy(self) -> CacheEntryReservation:
        return CacheEntryReservation(
            code=self.code,
            label=self.label,
            description=self.description,
            phone=self.phone,
            priority=self.priority,
            score=self.score,
            archived=self.archived,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cache_entry_reservation(code: str, label: str) -> CacheEntryReservation:
    """Starts a cache entry reservation in status created."""
    return CacheEntryReservation(
        code=code,
        label=label,
        description="",
        phone="",
        priority=0,
        score=0.0,
        archived=False,
        partition="",
        status=CacheEntryReservationStatus.CREATED,
    )


class CacheEntryReservationRule(Protocol):
    """A rule a cache entry reservation must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryReservation) -> list[str]: ...


@dataclass
class CacheEntryReservationPriorityRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryReservation) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryReservationCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryReservationRequiredPhoneRule:
    message: str

    def check(self, item: CacheEntryReservation) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryReservationRequiredLabelRule:
    message: str

    def check(self, item: CacheEntryReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryReservationCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryReservationValidator:
    """Runs every rule of a cache entry reservation."""

    rules: list[CacheEntryReservationRule]

    def validate(self, item: CacheEntryReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_reservation_validator() -> CacheEntryReservationValidator:
    return CacheEntryReservationValidator(
        rules=[CacheEntryReservationPriorityRangeRule(min=80, max=80), CacheEntryReservationCodeLengthRule(max_length=3600), CacheEntryReservationRequiredPhoneRule(message="cache entry reservation needs an entry"), CacheEntryReservationRequiredLabelRule(message="cache entry reservation needs a value"), CacheEntryReservationCodePrefixRule(prefix="OPS")],
    )


class CacheEntryReservationStore(Protocol):
    """Keeps cache entry reservations by code."""

    def find(self, code: str) -> CacheEntryReservation | None: ...

    def save(self, item: CacheEntryReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryReservation]: ...


@dataclass
class MemoryCacheEntryReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryReservation]
    order: list[str]

    def find(self, code: str) -> CacheEntryReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryReservation) -> None:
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

    def list(self) -> list[CacheEntryReservation]:
        out: list[CacheEntryReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_reservation_store() -> CacheEntryReservationStore:
    return MemoryCacheEntryReservationStore(items={}, order=[])


@dataclass
class CachedCacheEntryReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryReservationStore
    entries: dict[str, CacheEntryReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryReservation]:
        return self.inner.list()


def new_cached_cache_entry_reservation_store(
    inner: MemoryCacheEntryReservationStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryReservationStore:
    return CachedCacheEntryReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryReservationQuery:
    """Selects cache entry reservations. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryReservation]) -> list[CacheEntryReservation]:
        matched: list[CacheEntryReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_reservations(
    store: CacheEntryReservationStore,
    query: CacheEntryReservationQuery,
) -> list[CacheEntryReservation]:
    return query.apply(store.list())


@dataclass
class CacheEntryReservationView:
    """How screens and exports show a cache entry reservation."""

    code: str
    label: str
    description: str
    phone_text: str
    priority: str
    score: str
    archived_text: str
    partition_text: str
    status_label: str


def to_cache_entry_reservation_view(item: CacheEntryReservation) -> CacheEntryReservationView:
    return CacheEntryReservationView(
        code=item.code,
        label=item.label,
        description=item.description,
        phone_text=item.phone,
        priority=str(item.priority),
        score=format(item.score, ".2f"),
        archived_text=f"{item.archived}",
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_reservation_views(items: list[CacheEntryReservation]) -> list[CacheEntryReservationView]:
    views: list[CacheEntryReservationView] = []
    for item in items:
        views.append(to_cache_entry_reservation_view(item))
    return views


def sum_cache_entry_reservation_view(view: CacheEntryReservationView) -> float:
    parsed_priority = int(view.priority)
    parsed_score = float(view.score)
    return float(parsed_priority) + parsed_score


def merge_cache_entry_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cache_entry_reservation(score: float) -> str:
    """Names the band a cache entry reservation score falls in."""
    if score < 1.6:
        return "ok"
    if score < 38.2:
        return "critical"
    return "low"


def normalize_cache_entry_reservation_code(code: str) -> str:
    """Puts a cache entry reservation code in its canonical CER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CER-"):
        return clean
    return f"CER-{clean.replace(' ', '-')}"


def summarize_tiered_view_exceptions_for_reservation(items: list[TieredViewException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_cache_entry_reservations_from_exception(items: list[TieredViewException]) -> list[CacheEntryReservation]:
    out: list[CacheEntryReservation] = []
    for item in items:
        derived = new_cache_entry_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_cache_entry_reservation(item: CacheEntryReservation) -> str:
    return classify_global_view_cycle(item.weighted_load())
