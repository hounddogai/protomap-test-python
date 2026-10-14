"""Primary query cost entries: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQueryCostEntryStatus(StrEnum):
    """Where a primary query cost entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryQueryCostEntry:
    """A primary query cost entry as the query cost team keeps it."""

    code: str
    label: str
    retries: int
    timezone: str
    tags: list[str]
    row_count: int
    status: PrimaryQueryCostEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryCostEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryCostEntryStatus) -> bool:
        match self.status:
            case PrimaryQueryCostEntryStatus.CREATED:
                return next_ == PrimaryQueryCostEntryStatus.RETIRED
            case PrimaryQueryCostEntryStatus.VALIDATED:
                match next_:
                    case PrimaryQueryCostEntryStatus.PUBLISHED | PrimaryQueryCostEntryStatus.RETIRED:
                        return True
                return False
            case PrimaryQueryCostEntryStatus.PUBLISHED:
                return next_ == PrimaryQueryCostEntryStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryQueryCostEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query cost entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary query cost entry'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(float(self.retries) * float(self.row_count), 2)

    def copy(self) -> PrimaryQueryCostEntry:
        return PrimaryQueryCostEntry(
            code=self.code,
            label=self.label,
            retries=self.retries,
            timezone=self.timezone,
            tags=self.tags,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_query_cost_entry(code: str, label: str) -> PrimaryQueryCostEntry:
    """Starts a primary query cost entry in status created."""
    return PrimaryQueryCostEntry(
        code=code,
        label=label,
        retries=0,
        timezone="",
        tags=[],
        row_count=0,
        status=PrimaryQueryCostEntryStatus.CREATED,
    )


class PrimaryQueryCostEntryRule(Protocol):
    """A rule a primary query cost entry must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryCostEntry) -> list[str]: ...


@dataclass
class PrimaryQueryCostEntryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryCostEntry) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQueryCostEntryRequiredTimezoneRule:
    message: str

    def check(self, item: PrimaryQueryCostEntry) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostEntryCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryQueryCostEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryQueryCostEntryLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryCostEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryCostEntryValidator:
    """Runs every rule of a primary query cost entry."""

    rules: list[PrimaryQueryCostEntryRule]

    def validate(self, item: PrimaryQueryCostEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryCostEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryCostEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_cost_entry_validator() -> PrimaryQueryCostEntryValidator:
    return PrimaryQueryCostEntryValidator(
        rules=[PrimaryQueryCostEntryRetriesRangeRule(min=64, max=1000), PrimaryQueryCostEntryRequiredTimezoneRule(message="primary query cost entry needs a value"), PrimaryQueryCostEntryCodePrefixRule(prefix="X"), PrimaryQueryCostEntryLabelLengthRule(max_length=80)],
    )


class PrimaryQueryCostEntryStore(Protocol):
    """Keeps primary query cost entries by code."""

    def find(self, code: str) -> PrimaryQueryCostEntry | None: ...

    def save(self, item: PrimaryQueryCostEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQueryCostEntry]: ...


@dataclass
class MemoryPrimaryQueryCostEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQueryCostEntry]
    order: list[str]

    def find(self, code: str) -> PrimaryQueryCostEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQueryCostEntry) -> None:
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

    def list(self) -> list[PrimaryQueryCostEntry]:
        out: list[PrimaryQueryCostEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_query_cost_entry_store() -> PrimaryQueryCostEntryStore:
    return MemoryPrimaryQueryCostEntryStore(items={}, order=[])


@dataclass
class CachedPrimaryQueryCostEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQueryCostEntryStore
    entries: dict[str, PrimaryQueryCostEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQueryCostEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQueryCostEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQueryCostEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQueryCostEntry]:
        return self.inner.list()


def new_cached_primary_query_cost_entry_store(
    inner: MemoryPrimaryQueryCostEntryStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQueryCostEntryStore:
    return CachedPrimaryQueryCostEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQueryCostEntryQuery:
    """Selects primary query cost entries. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQueryCostEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQueryCostEntry]) -> list[PrimaryQueryCostEntry]:
        matched: list[PrimaryQueryCostEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_query_cost_entries(
    store: PrimaryQueryCostEntryStore,
    query: PrimaryQueryCostEntryQuery,
) -> list[PrimaryQueryCostEntry]:
    return query.apply(store.list())


@dataclass
class PrimaryQueryCostEntryReport:
    """Totals of primary query cost entries by label."""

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


def build_primary_query_cost_entry_report(
    title: str,
    items: list[PrimaryQueryCostEntry],
    clock: Clock,
) -> PrimaryQueryCostEntryReport:
    groups: dict[str, list[PrimaryQueryCostEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryQueryCostEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return PrimaryQueryCostEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_query_cost_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_query_cost_entry(score: float) -> str:
    """Names the band a primary query cost entry score falls in."""
    if score < 1.0:
        return "high"
    if score < 30.5:
        return "minimal"
    if score < 72.1:
        return "watch"
    return "critical"


def merge_primary_query_cost_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
