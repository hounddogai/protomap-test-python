"""Measure entries: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.summary.tiered_view_cycle import tiered_view_cycle_bucket
from acme_data.domains.semantic.view.summary.view_digest import ViewDigest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureEntryStatus(StrEnum):
    """Where a measure entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MeasureEntry:
    """A measure entry. Its code is unique within a tenant."""

    code: str
    name: str
    summary: str
    tags: list[str]
    pinned: bool
    attributes: dict[str, str]
    amount: float
    status: MeasureEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MeasureEntryStatus) -> bool:
        match self.status:
            case MeasureEntryStatus.OPEN:
                return next_ == MeasureEntryStatus.RESOLVED
            case MeasureEntryStatus.IN_REVIEW:
                return next_ == MeasureEntryStatus.RESOLVED
            case MeasureEntryStatus.RESOLVED:
                return next_ == MeasureEntryStatus.REOPENED
            case MeasureEntryStatus.REOPENED:
                match next_:
                    case MeasureEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> MeasureEntry:
        return MeasureEntry(
            code=self.code,
            name=self.name,
            summary=self.summary,
            tags=self.tags,
            pinned=self.pinned,
            attributes=self.attributes,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_entry(code: str, name: str) -> MeasureEntry:
    """Starts a measure entry in status open."""
    return MeasureEntry(
        code=code,
        name=name,
        summary="",
        tags=[],
        pinned=False,
        attributes={},
        amount=0.0,
        status=MeasureEntryStatus.OPEN,
    )


class MeasureEntryRule(Protocol):
    """A rule a measure entry must pass. Check returns its problems, or none."""

    def check(self, item: MeasureEntry) -> list[str]: ...


@dataclass
class MeasureEntrySummaryLengthRule:
    max_length: int

    def check(self, item: MeasureEntry) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureEntryAmountRangeRule:
    min: float
    max: float

    def check(self, item: MeasureEntry) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureEntryCodeLengthRule:
    max_length: int

    def check(self, item: MeasureEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureEntryRequiredSummaryRule:
    message: str

    def check(self, item: MeasureEntry) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureEntryAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: MeasureEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is below minimum"]
        return []


@dataclass
class MeasureEntryValidator:
    """Runs every rule of a measure entry."""

    rules: list[MeasureEntryRule]

    def validate(self, item: MeasureEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_entry_validator() -> MeasureEntryValidator:
    return MeasureEntryValidator(
        rules=[MeasureEntrySummaryLengthRule(max_length=86400), MeasureEntryAmountRangeRule(min=1.0, max=4400.7), MeasureEntryCodeLengthRule(max_length=255), MeasureEntryRequiredSummaryRule(message="measure entry needs a value"), MeasureEntryAllowedSummaryRule(allowed=["scheduled", "adaptive"])],
    )


class MeasureEntryStore(Protocol):
    """Keeps measure entries by code."""

    def find(self, code: str) -> MeasureEntry | None: ...

    def save(self, item: MeasureEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureEntry]: ...


@dataclass
class MemoryMeasureEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureEntry]
    order: list[str]

    def find(self, code: str) -> MeasureEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureEntry) -> None:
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

    def list(self) -> list[MeasureEntry]:
        out: list[MeasureEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_entry_store() -> MeasureEntryStore:
    return MemoryMeasureEntryStore(items={}, order=[])


@dataclass
class CachedMeasureEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureEntryStore
    entries: dict[str, MeasureEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureEntry]:
        return self.inner.list()


def new_cached_measure_entry_store(inner: MemoryMeasureEntryStore, ttl: int, clock: Clock) -> MeasureEntryStore:
    return CachedMeasureEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureEntryQuery:
    """Selects measure entries. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureEntry]) -> list[MeasureEntry]:
        matched: list[MeasureEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_entries(store: MeasureEntryStore, query: MeasureEntryQuery) -> list[MeasureEntry]:
    return query.apply(store.list())


@dataclass
class MeasureEntryReport:
    """Totals of measure entries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_measure_entry_report(title: str, items: list[MeasureEntry], clock: Clock) -> MeasureEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return MeasureEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def measure_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66701.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66701.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_measure_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_measure_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_view_digests_for_entry(items: list[ViewDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_measure_entries_from_digest(items: list[ViewDigest]) -> list[MeasureEntry]:
    out: list[MeasureEntry] = []
    for item in items:
        derived = new_measure_entry(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_measure_entry(item: MeasureEntry) -> str:
    return tiered_view_cycle_bucket(item.measured_value())
