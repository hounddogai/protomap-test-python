"""Primary notebook entries: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryNotebookEntryStatus(StrEnum):
    """Where a primary notebook entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryNotebookEntry:
    """A primary notebook entry as the notebook team keeps it."""

    code: str
    label: str
    tags: list[str]
    budget: float
    bytes_scanned: int
    batch_size: int
    locale: str
    accuracy: float
    timezone: str
    version: int
    threshold: float
    status: PrimaryNotebookEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryNotebookEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryNotebookEntryStatus) -> bool:
        match self.status:
            case PrimaryNotebookEntryStatus.PLANNED:
                return next_ == PrimaryNotebookEntryStatus.SCHEDULED or next_ == PrimaryNotebookEntryStatus.CANCELLED
            case PrimaryNotebookEntryStatus.SCHEDULED:
                match next_:
                    case PrimaryNotebookEntryStatus.COMPLETED | PrimaryNotebookEntryStatus.CANCELLED:
                        return True
                return False
            case PrimaryNotebookEntryStatus.IN_PROGRESS:
                return next_ == PrimaryNotebookEntryStatus.COMPLETED or next_ == PrimaryNotebookEntryStatus.CANCELLED
            case PrimaryNotebookEntryStatus.COMPLETED:
                return next_ == PrimaryNotebookEntryStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryNotebookEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary notebook entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.threshold + float(self.bytes_scanned), 2)

    def copy(self) -> PrimaryNotebookEntry:
        return PrimaryNotebookEntry(
            code=self.code,
            label=self.label,
            tags=self.tags,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            batch_size=self.batch_size,
            locale=self.locale,
            accuracy=self.accuracy,
            timezone=self.timezone,
            version=self.version,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_notebook_entry(code: str, label: str) -> PrimaryNotebookEntry:
    """Starts a primary notebook entry in status planned."""
    return PrimaryNotebookEntry(
        code=code,
        label=label,
        tags=[],
        budget=0.0,
        bytes_scanned=0,
        batch_size=0,
        locale="",
        accuracy=0.0,
        timezone="",
        version=0,
        threshold=0.0,
        status=PrimaryNotebookEntryStatus.PLANNED,
    )


class PrimaryNotebookEntryRule(Protocol):
    """A rule a primary notebook entry must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryNotebookEntry) -> list[str]: ...


@dataclass
class PrimaryNotebookEntryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryNotebookEntry) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryNotebookEntryCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryNotebookEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryNotebookEntryRequiredLabelRule:
    message: str

    def check(self, item: PrimaryNotebookEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryNotebookEntryTimezoneLengthRule:
    max_length: int

    def check(self, item: PrimaryNotebookEntry) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryNotebookEntryCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryNotebookEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryNotebookEntryBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryNotebookEntry) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryNotebookEntryValidator:
    """Runs every rule of a primary notebook entry."""

    rules: list[PrimaryNotebookEntryRule]

    def validate(self, item: PrimaryNotebookEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryNotebookEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryNotebookEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_notebook_entry_validator() -> PrimaryNotebookEntryValidator:
    return PrimaryNotebookEntryValidator(
        rules=[PrimaryNotebookEntryBytesScannedRangeRule(min=255, max=1000), PrimaryNotebookEntryCodePrefixRule(prefix="X"), PrimaryNotebookEntryRequiredLabelRule(message="primary notebook entry needs this field"), PrimaryNotebookEntryTimezoneLengthRule(max_length=86400), PrimaryNotebookEntryCodeLengthRule(max_length=3600), PrimaryNotebookEntryBudgetRangeRule(min=6.9, max=1397.5)],
    )


class PrimaryNotebookEntryStore(Protocol):
    """Keeps primary notebook entries by code."""

    def find(self, code: str) -> PrimaryNotebookEntry | None: ...

    def save(self, item: PrimaryNotebookEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryNotebookEntry]: ...


@dataclass
class MemoryPrimaryNotebookEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryNotebookEntry]
    order: list[str]

    def find(self, code: str) -> PrimaryNotebookEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryNotebookEntry) -> None:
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

    def list(self) -> list[PrimaryNotebookEntry]:
        out: list[PrimaryNotebookEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_notebook_entry_store() -> PrimaryNotebookEntryStore:
    return MemoryPrimaryNotebookEntryStore(items={}, order=[])


@dataclass
class CachedPrimaryNotebookEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryNotebookEntryStore
    entries: dict[str, PrimaryNotebookEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryNotebookEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryNotebookEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryNotebookEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryNotebookEntry]:
        return self.inner.list()


def new_cached_primary_notebook_entry_store(
    inner: MemoryPrimaryNotebookEntryStore,
    ttl: int,
    clock: Clock,
) -> PrimaryNotebookEntryStore:
    return CachedPrimaryNotebookEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryNotebookEntryQuery:
    """Selects primary notebook entries. Empty fields match all."""

    locale: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryNotebookEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryNotebookEntry]) -> list[PrimaryNotebookEntry]:
        matched: list[PrimaryNotebookEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_notebook_entries(
    store: PrimaryNotebookEntryStore,
    query: PrimaryNotebookEntryQuery,
) -> list[PrimaryNotebookEntry]:
    return query.apply(store.list())


@dataclass
class PrimaryNotebookEntryView:
    """How screens and exports show a primary notebook entry."""

    code_text: str
    label_text: str
    budget: str
    bytes_scanned: str
    batch_size_text: str
    locale: str
    accuracy: str
    timezone: str
    version: str
    threshold_text: str
    status_label: str


def to_primary_notebook_entry_view(item: PrimaryNotebookEntry) -> PrimaryNotebookEntryView:
    return PrimaryNotebookEntryView(
        code_text=item.code,
        label_text=item.label,
        budget=format(item.budget, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        batch_size_text=str(item.batch_size),
        locale=item.locale,
        accuracy=format(item.accuracy, ".2f"),
        timezone=item.timezone,
        version=str(item.version),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_notebook_entry_views(items: list[PrimaryNotebookEntry]) -> list[PrimaryNotebookEntryView]:
    views: list[PrimaryNotebookEntryView] = []
    for item in items:
        views.append(to_primary_notebook_entry_view(item))
    return views


def sum_primary_notebook_entry_view(view: PrimaryNotebookEntryView) -> float:
    parsed_budget = float(view.budget)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_budget + float(parsed_bytes_scanned) + float(parsed_batch_size)


@dataclass
class PrimaryNotebookEntryReport:
    """Totals of primary notebook entries by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_primary_notebook_entry_report(
    title: str,
    items: list[PrimaryNotebookEntry],
    clock: Clock,
) -> PrimaryNotebookEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryNotebookEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_notebook_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def primary_notebook_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15962.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15962.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_notebook_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-notebook-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_notebook_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
