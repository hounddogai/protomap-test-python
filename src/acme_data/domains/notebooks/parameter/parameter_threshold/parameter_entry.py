"""Parameter entries: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_bundle.lenient_notebook_window import LenientNotebookWindow
from acme_data.domains.notebooks.notebook.notebook_bundle.seasonal_notebook_bundle import (
    classify_seasonal_notebook_bundle,
)
from acme_data.domains.notebooks.snapshot.record_item.adaptive_snapshot_record import AdaptiveSnapshotRecord
from acme_data.domains.notebooks.snapshot.record_item.snapshot_metric import classify_snapshot_metric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ParameterEntryStatus(StrEnum):
    """Where a parameter entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterEntry:
    """The record of a parameter entry and its current status."""

    code: str
    name: str
    row_count: int
    timezone: str
    accuracy: float
    external_ref: str
    created_at: int
    checksum: str
    status: ParameterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterEntryStatus) -> bool:
        match self.status:
            case ParameterEntryStatus.REQUESTED:
                return next_ == ParameterEntryStatus.GRANTED or next_ == ParameterEntryStatus.EXPIRED
            case ParameterEntryStatus.GRANTED:
                return next_ == ParameterEntryStatus.REVOKED or next_ == ParameterEntryStatus.EXPIRED
            case ParameterEntryStatus.REVOKED:
                return next_ == ParameterEntryStatus.EXPIRED
        return False

    def move_to(self, next_: ParameterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'parameter entry'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.created_at) - float(self.row_count), 2)

    def copy(self) -> ParameterEntry:
        return ParameterEntry(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            timezone=self.timezone,
            accuracy=self.accuracy,
            external_ref=self.external_ref,
            created_at=self.created_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_entry(code: str, name: str) -> ParameterEntry:
    """Starts a parameter entry in status requested."""
    return ParameterEntry(
        code=code,
        name=name,
        row_count=0,
        timezone="",
        accuracy=0.0,
        external_ref="",
        created_at=0,
        checksum="",
        status=ParameterEntryStatus.REQUESTED,
    )


class ParameterEntryRule(Protocol):
    """A rule a parameter entry must pass. Check returns its problems, or none."""

    def check(self, item: ParameterEntry) -> list[str]: ...


@dataclass
class ParameterEntryRequiredNameRule:
    message: str

    def check(self, item: ParameterEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterEntryCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ParameterEntry) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterEntryTimezoneLengthRule:
    max_length: int

    def check(self, item: ParameterEntry) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterEntryRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ParameterEntry) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ParameterEntryRequiredTimezoneRule:
    message: str

    def check(self, item: ParameterEntry) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterEntryRequiredCodeRule:
    message: str

    def check(self, item: ParameterEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterEntryValidator:
    """Runs every rule of a parameter entry."""

    rules: list[ParameterEntryRule]

    def validate(self, item: ParameterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_entry_validator() -> ParameterEntryValidator:
    return ParameterEntryValidator(
        rules=[ParameterEntryRequiredNameRule(message="parameter entry needs a value"), ParameterEntryCreatedAtRangeRule(min=32, max=120), ParameterEntryTimezoneLengthRule(max_length=16), ParameterEntryRowCountRangeRule(min=64, max=86400), ParameterEntryRequiredTimezoneRule(message="parameter entry needs an entry"), ParameterEntryRequiredCodeRule(message="parameter entry needs an entry")],
    )


class ParameterEntryStore(Protocol):
    """Keeps parameter entries by code."""

    def find(self, code: str) -> ParameterEntry | None: ...

    def save(self, item: ParameterEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterEntry]: ...


@dataclass
class MemoryParameterEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterEntry]
    order: list[str]

    def find(self, code: str) -> ParameterEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterEntry) -> None:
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

    def list(self) -> list[ParameterEntry]:
        out: list[ParameterEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_entry_store() -> ParameterEntryStore:
    return MemoryParameterEntryStore(items={}, order=[])


@dataclass
class CachedParameterEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterEntryStore
    entries: dict[str, ParameterEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterEntry]:
        return self.inner.list()


def new_cached_parameter_entry_store(
    inner: MemoryParameterEntryStore,
    ttl: int,
    clock: Clock,
) -> ParameterEntryStore:
    return CachedParameterEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterEntryQuery:
    """Selects parameter entries. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterEntry]) -> list[ParameterEntry]:
        matched: list[ParameterEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_entries(store: ParameterEntryStore, query: ParameterEntryQuery) -> list[ParameterEntry]:
    return query.apply(store.list())


@dataclass
class ParameterEntryView:
    """How screens and exports show a parameter entry."""

    code_text: str
    name: str
    row_count_text: str
    timezone: str
    accuracy: str
    external_ref: str
    created_at_text: str
    checksum: str
    status_label: str


def to_parameter_entry_view(item: ParameterEntry) -> ParameterEntryView:
    return ParameterEntryView(
        code_text=truncate(item.code, 64),
        name=item.name,
        row_count_text=str(item.row_count),
        timezone=truncate(item.timezone, 64),
        accuracy=format(item.accuracy, ".2f"),
        external_ref=truncate(item.external_ref, 80),
        created_at_text=str(item.created_at),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_parameter_entry_views(items: list[ParameterEntry]) -> list[ParameterEntryView]:
    views: list[ParameterEntryView] = []
    for item in items:
        views.append(to_parameter_entry_view(item))
    return views


def sum_parameter_entry_view(view: ParameterEntryView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_accuracy = float(view.accuracy)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_row_count) + parsed_accuracy + float(parsed_created_at)


@dataclass
class ParameterEntryWorkflow:
    """Moves parameter entries through their life cycle and keeps a journal of what it did."""

    store: ParameterEntryStore
    validator: ParameterEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_parameter_entry_workflow(store: ParameterEntryStore, clock: Clock) -> ParameterEntryWorkflow:
    return ParameterEntryWorkflow(
        store=store,
        validator=default_parameter_entry_validator(),
        clock=clock,
        journal=[],
    )


def normalize_parameter_entry_code(code: str) -> str:
    """Puts a parameter entry code in its canonical PE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PE-"):
        return clean
    return f"PE-{clean.replace(' ', '-')}"


def parameter_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def parameter_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_lenient_notebook_windows_for_entry(items: list[LenientNotebookWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_parameter_entries_from_window(items: list[LenientNotebookWindow]) -> list[ParameterEntry]:
    out: list[ParameterEntry] = []
    for item in items:
        derived = new_parameter_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_parameter_entry(item: ParameterEntry) -> str:
    return classify_seasonal_notebook_bundle(item.adjusted_load())


def summarize_adaptive_snapshot_records_for_entry(items: list[AdaptiveSnapshotRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_parameter_entries_from_record(items: list[AdaptiveSnapshotRecord]) -> list[ParameterEntry]:
    out: list[ParameterEntry] = []
    for item in items:
        derived = new_parameter_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_parameter_entry(item: ParameterEntry) -> str:
    return classify_snapshot_metric(item.adjusted_load())
