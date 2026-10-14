"""Manual steward entries: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualStewardEntryStatus(StrEnum):
    """Where a manual steward entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualStewardEntry:
    """A manual steward entry as the steward team keeps it."""

    code: str
    label: str
    country: str
    amount: float
    drift: float
    category: str
    row_count: int
    active: bool
    status: ManualStewardEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualStewardEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualStewardEntryStatus) -> bool:
        match self.status:
            case ManualStewardEntryStatus.PLANNED:
                match next_:
                    case ManualStewardEntryStatus.SCHEDULED | ManualStewardEntryStatus.IN_PROGRESS:
                        return True
                return False
            case ManualStewardEntryStatus.SCHEDULED:
                match next_:
                    case ManualStewardEntryStatus.COMPLETED:
                        return True
                return False
            case ManualStewardEntryStatus.IN_PROGRESS:
                return next_ == ManualStewardEntryStatus.COMPLETED or next_ == ManualStewardEntryStatus.CANCELLED
            case ManualStewardEntryStatus.COMPLETED:
                return next_ == ManualStewardEntryStatus.CANCELLED
        return False

    def move_to(self, next_: ManualStewardEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual steward entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual steward entry'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.row_count) - self.amount, 2)

    def copy(self) -> ManualStewardEntry:
        return ManualStewardEntry(
            code=self.code,
            label=self.label,
            country=self.country,
            amount=self.amount,
            drift=self.drift,
            category=self.category,
            row_count=self.row_count,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_steward_entry(code: str, label: str) -> ManualStewardEntry:
    """Starts a manual steward entry in status planned."""
    return ManualStewardEntry(
        code=code,
        label=label,
        country="",
        amount=0.0,
        drift=0.0,
        category="",
        row_count=0,
        active=False,
        status=ManualStewardEntryStatus.PLANNED,
    )


class ManualStewardEntryRule(Protocol):
    """A rule a manual steward entry must pass. Check returns its problems, or none."""

    def check(self, item: ManualStewardEntry) -> list[str]: ...


@dataclass
class ManualStewardEntryRequiredCountryRule:
    message: str

    def check(self, item: ManualStewardEntry) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStewardEntryAmountRangeRule:
    min: float
    max: float

    def check(self, item: ManualStewardEntry) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualStewardEntryLabelLengthRule:
    max_length: int

    def check(self, item: ManualStewardEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualStewardEntryValidator:
    """Runs every rule of a manual steward entry."""

    rules: list[ManualStewardEntryRule]

    def validate(self, item: ManualStewardEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualStewardEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualStewardEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_steward_entry_validator() -> ManualStewardEntryValidator:
    return ManualStewardEntryValidator(
        rules=[ManualStewardEntryRequiredCountryRule(message="manual steward entry needs a value"), ManualStewardEntryAmountRangeRule(min=8.5, max=1020.6), ManualStewardEntryLabelLengthRule(max_length=80)],
    )


class ManualStewardEntryStore(Protocol):
    """Keeps manual steward entries by code."""

    def find(self, code: str) -> ManualStewardEntry | None: ...

    def save(self, item: ManualStewardEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualStewardEntry]: ...


@dataclass
class MemoryManualStewardEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualStewardEntry]
    order: list[str]

    def find(self, code: str) -> ManualStewardEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualStewardEntry) -> None:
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

    def list(self) -> list[ManualStewardEntry]:
        out: list[ManualStewardEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_steward_entry_store() -> ManualStewardEntryStore:
    return MemoryManualStewardEntryStore(items={}, order=[])


@dataclass
class CachedManualStewardEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualStewardEntryStore
    entries: dict[str, ManualStewardEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualStewardEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualStewardEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualStewardEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualStewardEntry]:
        return self.inner.list()


def new_cached_manual_steward_entry_store(
    inner: MemoryManualStewardEntryStore,
    ttl: int,
    clock: Clock,
) -> ManualStewardEntryStore:
    return CachedManualStewardEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualStewardEntryQuery:
    """Selects manual steward entries. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualStewardEntry) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualStewardEntry]) -> list[ManualStewardEntry]:
        matched: list[ManualStewardEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_steward_entries(
    store: ManualStewardEntryStore,
    query: ManualStewardEntryQuery,
) -> list[ManualStewardEntry]:
    return query.apply(store.list())


@dataclass
class ManualStewardEntryView:
    """How screens and exports show a manual steward entry."""

    code: str
    label: str
    country: str
    amount: str
    drift_text: str
    category_text: str
    row_count: str
    active: str
    status_label: str


def to_manual_steward_entry_view(item: ManualStewardEntry) -> ManualStewardEntryView:
    return ManualStewardEntryView(
        code=item.code,
        label=item.label,
        country=item.country,
        amount=format(item.amount, ".2f"),
        drift_text=format(item.drift, ".2f"),
        category_text=item.category,
        row_count=str(item.row_count),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_steward_entry_views(items: list[ManualStewardEntry]) -> list[ManualStewardEntryView]:
    views: list[ManualStewardEntryView] = []
    for item in items:
        views.append(to_manual_steward_entry_view(item))
    return views


def sum_manual_steward_entry_view(view: ManualStewardEntryView) -> float:
    parsed_amount = float(view.amount)
    parsed_drift = float(view.drift_text)
    parsed_row_count = int(view.row_count)
    return parsed_amount + parsed_drift + float(parsed_row_count)


@dataclass
class ManualStewardEntryReport:
    """Totals of manual steward entries by country."""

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


def build_manual_steward_entry_report(
    title: str,
    items: list[ManualStewardEntry],
    clock: Clock,
) -> ManualStewardEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualStewardEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualStewardEntryCoordinator:
    """Moves manual steward entries through their life cycle and keeps a journal of what it did."""

    store: ManualStewardEntryStore
    validator: ManualStewardEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual steward entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualStewardEntryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual steward entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualStewardEntryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_steward_entry_coordinator(
    store: ManualStewardEntryStore,
    clock: Clock,
) -> ManualStewardEntryCoordinator:
    return ManualStewardEntryCoordinator(
        store=store,
        validator=default_manual_steward_entry_validator(),
        clock=clock,
        journal=[],
    )


def manual_steward_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79232.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79232.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_steward_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_manual_steward_entry_code(code: str) -> str:
    """Puts a manual steward entry code in its canonical MSE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSE-"):
        return clean
    return f"MSE-{clean.replace(' ', '-')}"
