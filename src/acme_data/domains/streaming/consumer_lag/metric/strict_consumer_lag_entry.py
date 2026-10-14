"""Strict consumer lag entries: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictConsumerLagEntryStatus(StrEnum):
    """Where a strict consumer lag entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictConsumerLagEntry:
    """One strict consumer lag entry, with what the planners need to act on it."""

    code: str
    name: str
    notes: str
    external_ref: str
    ends_at: int
    country: str
    phone: str
    owner_team: str
    status: StrictConsumerLagEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsumerLagEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictConsumerLagEntryStatus) -> bool:
        match self.status:
            case StrictConsumerLagEntryStatus.IDLE:
                return next_ == StrictConsumerLagEntryStatus.DRAINING or next_ == StrictConsumerLagEntryStatus.STOPPED
            case StrictConsumerLagEntryStatus.WARMING:
                return next_ == StrictConsumerLagEntryStatus.DRAINING or next_ == StrictConsumerLagEntryStatus.STOPPED
            case StrictConsumerLagEntryStatus.READY:
                return next_ == StrictConsumerLagEntryStatus.DRAINING
            case StrictConsumerLagEntryStatus.DRAINING:
                return next_ == StrictConsumerLagEntryStatus.STOPPED
        return False

    def move_to(self, next_: StrictConsumerLagEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consumer lag entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> StrictConsumerLagEntry:
        return StrictConsumerLagEntry(
            code=self.code,
            name=self.name,
            notes=self.notes,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            country=self.country,
            phone=self.phone,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_consumer_lag_entry(code: str, name: str) -> StrictConsumerLagEntry:
    """Starts a strict consumer lag entry in status idle."""
    return StrictConsumerLagEntry(
        code=code,
        name=name,
        notes="",
        external_ref="",
        ends_at=0,
        country="",
        phone="",
        owner_team="",
        status=StrictConsumerLagEntryStatus.IDLE,
    )


class StrictConsumerLagEntryRule(Protocol):
    """A rule a strict consumer lag entry must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsumerLagEntry) -> list[str]: ...


@dataclass
class StrictConsumerLagEntryCodeLengthRule:
    max_length: int

    def check(self, item: StrictConsumerLagEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsumerLagEntryNameLengthRule:
    max_length: int

    def check(self, item: StrictConsumerLagEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsumerLagEntryRequiredNameRule:
    message: str

    def check(self, item: StrictConsumerLagEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConsumerLagEntryRequiredNotesRule:
    message: str

    def check(self, item: StrictConsumerLagEntry) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConsumerLagEntryValidator:
    """Runs every rule of a strict consumer lag entry."""

    rules: list[StrictConsumerLagEntryRule]

    def validate(self, item: StrictConsumerLagEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictConsumerLagEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsumerLagEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consumer_lag_entry_validator() -> StrictConsumerLagEntryValidator:
    return StrictConsumerLagEntryValidator(
        rules=[StrictConsumerLagEntryCodeLengthRule(max_length=3600), StrictConsumerLagEntryNameLengthRule(max_length=3600), StrictConsumerLagEntryRequiredNameRule(message="strict consumer lag entry needs a value"), StrictConsumerLagEntryRequiredNotesRule(message="strict consumer lag entry needs a value")],
    )


class StrictConsumerLagEntryStore(Protocol):
    """Keeps strict consumer lag entries by code."""

    def find(self, code: str) -> StrictConsumerLagEntry | None: ...

    def save(self, item: StrictConsumerLagEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConsumerLagEntry]: ...


@dataclass
class MemoryStrictConsumerLagEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConsumerLagEntry]
    order: list[str]

    def find(self, code: str) -> StrictConsumerLagEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConsumerLagEntry) -> None:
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

    def list(self) -> list[StrictConsumerLagEntry]:
        out: list[StrictConsumerLagEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_consumer_lag_entry_store() -> StrictConsumerLagEntryStore:
    return MemoryStrictConsumerLagEntryStore(items={}, order=[])


@dataclass
class CachedStrictConsumerLagEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConsumerLagEntryStore
    entries: dict[str, StrictConsumerLagEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConsumerLagEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConsumerLagEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConsumerLagEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConsumerLagEntry]:
        return self.inner.list()


def new_cached_strict_consumer_lag_entry_store(
    inner: MemoryStrictConsumerLagEntryStore,
    ttl: int,
    clock: Clock,
) -> StrictConsumerLagEntryStore:
    return CachedStrictConsumerLagEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConsumerLagEntryQuery:
    """Selects strict consumer lag entries. Empty fields match all."""

    country: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConsumerLagEntry) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConsumerLagEntry]) -> list[StrictConsumerLagEntry]:
        matched: list[StrictConsumerLagEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_consumer_lag_entries(
    store: StrictConsumerLagEntryStore,
    query: StrictConsumerLagEntryQuery,
) -> list[StrictConsumerLagEntry]:
    return query.apply(store.list())


@dataclass
class StrictConsumerLagEntryReport:
    """Totals of strict consumer lag entries by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_strict_consumer_lag_entry_report(
    title: str,
    items: list[StrictConsumerLagEntry],
    clock: Clock,
) -> StrictConsumerLagEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictConsumerLagEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictConsumerLagEntryCoordinator:
    """Moves strict consumer lag entries through their life cycle and keeps a journal of what it did."""

    store: StrictConsumerLagEntryStore
    validator: StrictConsumerLagEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consumer lag entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConsumerLagEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consumer lag entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConsumerLagEntryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_strict_consumer_lag_entry_coordinator(
    store: StrictConsumerLagEntryStore,
    clock: Clock,
) -> StrictConsumerLagEntryCoordinator:
    return StrictConsumerLagEntryCoordinator(
        store=store,
        validator=default_strict_consumer_lag_entry_validator(),
        clock=clock,
        journal=[],
    )


def strict_consumer_lag_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_strict_consumer_lag_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-consumer-lag-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_strict_consumer_lag_entry(score: float) -> str:
    """Names the band a strict consumer lag entry score falls in."""
    if score < 15.3:
        return "medium"
    if score < 68.2:
        return "low"
    if score < 84.5:
        return "minimal"
    if score < 90.1:
        return "ok"
    return "critical"


def merge_strict_consumer_lag_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
