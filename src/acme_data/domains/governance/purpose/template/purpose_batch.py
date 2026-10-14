"""Purpose batches: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeBatchStatus(StrEnum):
    """Where a purpose batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PurposeBatch:
    """A purpose batch as the purpose team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    country: str
    expires_at: int
    currency: str
    status: PurposeBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PurposeBatchStatus) -> bool:
        match self.status:
            case PurposeBatchStatus.PLANNED:
                match next_:
                    case PurposeBatchStatus.CANCELLED:
                        return True
                return False
            case PurposeBatchStatus.SCHEDULED:
                return next_ == PurposeBatchStatus.IN_PROGRESS
            case PurposeBatchStatus.IN_PROGRESS:
                return next_ == PurposeBatchStatus.COMPLETED or next_ == PurposeBatchStatus.CANCELLED
            case PurposeBatchStatus.COMPLETED:
                match next_:
                    case PurposeBatchStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> PurposeBatch:
        return PurposeBatch(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            country=self.country,
            expires_at=self.expires_at,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_purpose_batch(code: str, title: str) -> PurposeBatch:
    """Starts a purpose batch in status planned."""
    return PurposeBatch(
        code=code,
        title=title,
        attributes={},
        country="",
        expires_at=0,
        currency="",
        status=PurposeBatchStatus.PLANNED,
    )


class PurposeBatchRule(Protocol):
    """A rule a purpose batch must pass. Check returns its problems, or none."""

    def check(self, item: PurposeBatch) -> list[str]: ...


@dataclass
class PurposeBatchExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PurposeBatch) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeBatchRequiredCountryRule:
    message: str

    def check(self, item: PurposeBatch) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeBatchCountryLengthRule:
    max_length: int

    def check(self, item: PurposeBatch) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeBatchCurrencyLengthRule:
    max_length: int

    def check(self, item: PurposeBatch) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeBatchValidator:
    """Runs every rule of a purpose batch."""

    rules: list[PurposeBatchRule]

    def validate(self, item: PurposeBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_batch_validator() -> PurposeBatchValidator:
    return PurposeBatchValidator(
        rules=[PurposeBatchExpiresAtRangeRule(min=120, max=86400), PurposeBatchRequiredCountryRule(message="purpose batch needs this field"), PurposeBatchCountryLengthRule(max_length=32), PurposeBatchCurrencyLengthRule(max_length=3600)],
    )


class PurposeBatchStore(Protocol):
    """Keeps purpose batches by code."""

    def find(self, code: str) -> PurposeBatch | None: ...

    def save(self, item: PurposeBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeBatch]: ...


@dataclass
class MemoryPurposeBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeBatch]
    order: list[str]

    def find(self, code: str) -> PurposeBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeBatch) -> None:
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

    def list(self) -> list[PurposeBatch]:
        out: list[PurposeBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_batch_store() -> PurposeBatchStore:
    return MemoryPurposeBatchStore(items={}, order=[])


@dataclass
class CachedPurposeBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeBatchStore
    entries: dict[str, PurposeBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeBatch]:
        return self.inner.list()


def new_cached_purpose_batch_store(inner: MemoryPurposeBatchStore, ttl: int, clock: Clock) -> PurposeBatchStore:
    return CachedPurposeBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeBatchQuery:
    """Selects purpose batches. Empty fields match all."""

    country: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeBatch]) -> list[PurposeBatch]:
        matched: list[PurposeBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_batches(store: PurposeBatchStore, query: PurposeBatchQuery) -> list[PurposeBatch]:
    return query.apply(store.list())


@dataclass
class PurposeBatchView:
    """How screens and exports show a purpose batch."""

    code_text: str
    title: str
    country: str
    expires_at_text: str
    currency: str
    status_label: str


def to_purpose_batch_view(item: PurposeBatch) -> PurposeBatchView:
    return PurposeBatchView(
        code_text=item.code,
        title=item.title,
        country=item.country,
        expires_at_text=str(item.expires_at),
        currency=truncate(item.currency, 40),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_batch_views(items: list[PurposeBatch]) -> list[PurposeBatchView]:
    views: list[PurposeBatchView] = []
    for item in items:
        views.append(to_purpose_batch_view(item))
    return views


def sum_purpose_batch_view(view: PurposeBatchView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_expires_at)


@dataclass
class PurposeBatchReport:
    """Totals of purpose batches by country."""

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


def build_purpose_batch_report(title: str, items: list[PurposeBatch], clock: Clock) -> PurposeBatchReport:
    groups: dict[str, list[PurposeBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PurposeBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeBatchWorkflow:
    """Moves purpose batches through their life cycle and keeps a journal of what it did."""

    store: PurposeBatchStore
    validator: PurposeBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeBatchStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeBatchStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_purpose_batch_workflow(store: PurposeBatchStore, clock: Clock) -> PurposeBatchWorkflow:
    return PurposeBatchWorkflow(store=store, validator=default_purpose_batch_validator(), clock=clock, journal=[])


def purpose_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_purpose_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
