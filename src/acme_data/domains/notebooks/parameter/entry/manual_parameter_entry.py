"""Manual parameter entries: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualParameterEntryStatus(StrEnum):
    """Where a manual parameter entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualParameterEntry:
    """The record of a manual parameter entry and its current status."""

    code: str
    title: str
    partition: str
    margin: float
    retries: int
    status: ManualParameterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualParameterEntryStatus) -> bool:
        match self.status:
            case ManualParameterEntryStatus.CREATED:
                return next_ == ManualParameterEntryStatus.RETIRED
            case ManualParameterEntryStatus.VALIDATED:
                match next_:
                    case ManualParameterEntryStatus.PUBLISHED:
                        return True
                return False
            case ManualParameterEntryStatus.PUBLISHED:
                match next_:
                    case ManualParameterEntryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualParameterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual parameter entry'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.retries) - self.margin, 2)

    def copy(self) -> ManualParameterEntry:
        return ManualParameterEntry(
            code=self.code,
            title=self.title,
            partition=self.partition,
            margin=self.margin,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_parameter_entry(code: str, title: str) -> ManualParameterEntry:
    """Starts a manual parameter entry in status created."""
    return ManualParameterEntry(
        code=code,
        title=title,
        partition="",
        margin=0.0,
        retries=0,
        status=ManualParameterEntryStatus.CREATED,
    )


class ManualParameterEntryRule(Protocol):
    """A rule a manual parameter entry must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterEntry) -> list[str]: ...


@dataclass
class ManualParameterEntryCodeLengthRule:
    max_length: int

    def check(self, item: ManualParameterEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterEntryCodePrefixRule:
    prefix: str

    def check(self, item: ManualParameterEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualParameterEntryTitleLengthRule:
    max_length: int

    def check(self, item: ManualParameterEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterEntryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ManualParameterEntry) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualParameterEntryValidator:
    """Runs every rule of a manual parameter entry."""

    rules: list[ManualParameterEntryRule]

    def validate(self, item: ManualParameterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualParameterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_entry_validator() -> ManualParameterEntryValidator:
    return ManualParameterEntryValidator(
        rules=[ManualParameterEntryCodeLengthRule(max_length=86400), ManualParameterEntryCodePrefixRule(prefix="REF"), ManualParameterEntryTitleLengthRule(max_length=3600), ManualParameterEntryRetriesRangeRule(min=120, max=86400)],
    )


class ManualParameterEntryStore(Protocol):
    """Keeps manual parameter entries by code."""

    def find(self, code: str) -> ManualParameterEntry | None: ...

    def save(self, item: ManualParameterEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualParameterEntry]: ...


@dataclass
class MemoryManualParameterEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualParameterEntry]
    order: list[str]

    def find(self, code: str) -> ManualParameterEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualParameterEntry) -> None:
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

    def list(self) -> list[ManualParameterEntry]:
        out: list[ManualParameterEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_parameter_entry_store() -> ManualParameterEntryStore:
    return MemoryManualParameterEntryStore(items={}, order=[])


@dataclass
class CachedManualParameterEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualParameterEntryStore
    entries: dict[str, ManualParameterEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualParameterEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualParameterEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualParameterEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualParameterEntry]:
        return self.inner.list()


def new_cached_manual_parameter_entry_store(
    inner: MemoryManualParameterEntryStore,
    ttl: int,
    clock: Clock,
) -> ManualParameterEntryStore:
    return CachedManualParameterEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualParameterEntryQuery:
    """Selects manual parameter entries. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualParameterEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualParameterEntry]) -> list[ManualParameterEntry]:
        matched: list[ManualParameterEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_parameter_entries(
    store: ManualParameterEntryStore,
    query: ManualParameterEntryQuery,
) -> list[ManualParameterEntry]:
    return query.apply(store.list())


@dataclass
class ManualParameterEntryView:
    """How screens and exports show a manual parameter entry."""

    code: str
    title: str
    partition: str
    margin_text: str
    retries_text: str
    status_label: str


def to_manual_parameter_entry_view(item: ManualParameterEntry) -> ManualParameterEntryView:
    return ManualParameterEntryView(
        code=item.code,
        title=item.title,
        partition=truncate(item.partition, 120),
        margin_text=format(item.margin, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_manual_parameter_entry_views(items: list[ManualParameterEntry]) -> list[ManualParameterEntryView]:
    views: list[ManualParameterEntryView] = []
    for item in items:
        views.append(to_manual_parameter_entry_view(item))
    return views


def sum_manual_parameter_entry_view(view: ManualParameterEntryView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_retries = int(view.retries_text)
    return parsed_margin + float(parsed_retries)


@dataclass
class ManualParameterEntryReport:
    """Totals of manual parameter entries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_parameter_entry_report(
    title: str,
    items: list[ManualParameterEntry],
    clock: Clock,
) -> ManualParameterEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualParameterEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualParameterEntryCoordinator:
    """Moves manual parameter entries through their life cycle and keeps a journal of what it did."""

    store: ManualParameterEntryStore
    validator: ManualParameterEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualParameterEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualParameterEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_manual_parameter_entry_coordinator(
    store: ManualParameterEntryStore,
    clock: Clock,
) -> ManualParameterEntryCoordinator:
    return ManualParameterEntryCoordinator(
        store=store,
        validator=default_manual_parameter_entry_validator(),
        clock=clock,
        journal=[],
    )


def probe_manual_parameter_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-parameter-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_manual_parameter_entry(score: float) -> str:
    """Names the band a manual parameter entry score falls in."""
    if score < 16.6:
        return "ok"
    if score < 36.5:
        return "critical"
    return "low"


def manual_parameter_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75043.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75043.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_parameter_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
