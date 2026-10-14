"""Weighted steward entries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedStewardEntryStatus(StrEnum):
    """Where a weighted steward entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedStewardEntry:
    """One weighted steward entry, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    partition: str
    maximum: float
    bytes_scanned: int
    margin: float
    updated_at: int
    status: WeightedStewardEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedStewardEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedStewardEntryStatus) -> bool:
        match self.status:
            case WeightedStewardEntryStatus.REQUESTED:
                match next_:
                    case WeightedStewardEntryStatus.GRANTED | WeightedStewardEntryStatus.EXPIRED:
                        return True
                return False
            case WeightedStewardEntryStatus.GRANTED:
                match next_:
                    case WeightedStewardEntryStatus.REVOKED:
                        return True
                return False
            case WeightedStewardEntryStatus.REVOKED:
                return next_ == WeightedStewardEntryStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedStewardEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted steward entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) * self.margin, 2)

    def copy(self) -> WeightedStewardEntry:
        return WeightedStewardEntry(
            code=self.code,
            title=self.title,
            source=self.source,
            partition=self.partition,
            maximum=self.maximum,
            bytes_scanned=self.bytes_scanned,
            margin=self.margin,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_steward_entry(code: str, title: str) -> WeightedStewardEntry:
    """Starts a weighted steward entry in status requested."""
    return WeightedStewardEntry(
        code=code,
        title=title,
        source="",
        partition="",
        maximum=0.0,
        bytes_scanned=0,
        margin=0.0,
        updated_at=0,
        status=WeightedStewardEntryStatus.REQUESTED,
    )


class WeightedStewardEntryRule(Protocol):
    """A rule a weighted steward entry must pass. Check returns its problems, or none."""

    def check(self, item: WeightedStewardEntry) -> list[str]: ...


@dataclass
class WeightedStewardEntryAllowedSourceRule:
    allowed: list[str]

    def check(self, item: WeightedStewardEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is duplicated"]
        return []


@dataclass
class WeightedStewardEntryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedStewardEntry) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class WeightedStewardEntrySourceLengthRule:
    max_length: int

    def check(self, item: WeightedStewardEntry) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedStewardEntryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedStewardEntry) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedStewardEntryValidator:
    """Runs every rule of a weighted steward entry."""

    rules: list[WeightedStewardEntryRule]

    def validate(self, item: WeightedStewardEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedStewardEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedStewardEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_steward_entry_validator() -> WeightedStewardEntryValidator:
    return WeightedStewardEntryValidator(
        rules=[WeightedStewardEntryAllowedSourceRule(allowed=["legacy", "weighted"]), WeightedStewardEntryUpdatedAtRangeRule(min=120, max=1000), WeightedStewardEntrySourceLengthRule(max_length=86400), WeightedStewardEntryMaximumRangeRule(min=8.1, max=1345.7)],
    )


class WeightedStewardEntryStore(Protocol):
    """Keeps weighted steward entries by code."""

    def find(self, code: str) -> WeightedStewardEntry | None: ...

    def save(self, item: WeightedStewardEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedStewardEntry]: ...


@dataclass
class MemoryWeightedStewardEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedStewardEntry]
    order: list[str]

    def find(self, code: str) -> WeightedStewardEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedStewardEntry) -> None:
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

    def list(self) -> list[WeightedStewardEntry]:
        out: list[WeightedStewardEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_steward_entry_store() -> WeightedStewardEntryStore:
    return MemoryWeightedStewardEntryStore(items={}, order=[])


@dataclass
class CachedWeightedStewardEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedStewardEntryStore
    entries: dict[str, WeightedStewardEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedStewardEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedStewardEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedStewardEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedStewardEntry]:
        return self.inner.list()


def new_cached_weighted_steward_entry_store(
    inner: MemoryWeightedStewardEntryStore,
    ttl: int,
    clock: Clock,
) -> WeightedStewardEntryStore:
    return CachedWeightedStewardEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedStewardEntryQuery:
    """Selects weighted steward entries. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedStewardEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedStewardEntry]) -> list[WeightedStewardEntry]:
        matched: list[WeightedStewardEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_steward_entries(
    store: WeightedStewardEntryStore,
    query: WeightedStewardEntryQuery,
) -> list[WeightedStewardEntry]:
    return query.apply(store.list())


@dataclass
class WeightedStewardEntryView:
    """How screens and exports show a weighted steward entry."""

    code: str
    title: str
    source_text: str
    partition: str
    maximum: str
    bytes_scanned: str
    margin_text: str
    updated_at: str
    status_label: str


def to_weighted_steward_entry_view(item: WeightedStewardEntry) -> WeightedStewardEntryView:
    return WeightedStewardEntryView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 40),
        source_text=item.source,
        partition=item.partition,
        maximum=format(item.maximum, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        margin_text=format(item.margin, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_steward_entry_views(items: list[WeightedStewardEntry]) -> list[WeightedStewardEntryView]:
    views: list[WeightedStewardEntryView] = []
    for item in items:
        views.append(to_weighted_steward_entry_view(item))
    return views


def sum_weighted_steward_entry_view(view: WeightedStewardEntryView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_margin = float(view.margin_text)
    return parsed_maximum + float(parsed_bytes_scanned) + parsed_margin


@dataclass
class WeightedStewardEntryService:
    """Moves weighted steward entries through their life cycle and keeps a journal of what it did."""

    store: WeightedStewardEntryStore
    validator: WeightedStewardEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted steward entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedStewardEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted steward entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedStewardEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_steward_entry_service(
    store: WeightedStewardEntryStore,
    clock: Clock,
) -> WeightedStewardEntryService:
    return WeightedStewardEntryService(
        store=store,
        validator=default_weighted_steward_entry_validator(),
        clock=clock,
        journal=[],
    )


def weighted_steward_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_steward_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-steward-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
