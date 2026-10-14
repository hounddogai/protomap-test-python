"""Manual glossary term entries: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualGlossaryTermEntryStatus(StrEnum):
    """Where a manual glossary term entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualGlossaryTermEntry:
    """The record of a manual glossary term entry and its current status."""

    code: str
    label: str
    limit: int
    batch_size: int
    category: str
    job_id: str
    capacity: int
    unit: str
    status: ManualGlossaryTermEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualGlossaryTermEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualGlossaryTermEntryStatus) -> bool:
        match self.status:
            case ManualGlossaryTermEntryStatus.OPEN:
                return next_ == ManualGlossaryTermEntryStatus.IN_REVIEW or next_ == ManualGlossaryTermEntryStatus.REOPENED
            case ManualGlossaryTermEntryStatus.IN_REVIEW:
                return next_ == ManualGlossaryTermEntryStatus.ARCHIVED
            case ManualGlossaryTermEntryStatus.RESOLVED:
                match next_:
                    case ManualGlossaryTermEntryStatus.ARCHIVED:
                        return True
                return False
            case ManualGlossaryTermEntryStatus.REOPENED:
                match next_:
                    case ManualGlossaryTermEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualGlossaryTermEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual glossary term entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(float(self.batch_size) * float(self.limit), 2)

    def copy(self) -> ManualGlossaryTermEntry:
        return ManualGlossaryTermEntry(
            code=self.code,
            label=self.label,
            limit=self.limit,
            batch_size=self.batch_size,
            category=self.category,
            job_id=self.job_id,
            capacity=self.capacity,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_glossary_term_entry(code: str, label: str) -> ManualGlossaryTermEntry:
    """Starts a manual glossary term entry in status open."""
    return ManualGlossaryTermEntry(
        code=code,
        label=label,
        limit=0,
        batch_size=0,
        category="",
        job_id="",
        capacity=0,
        unit="",
        status=ManualGlossaryTermEntryStatus.OPEN,
    )


class ManualGlossaryTermEntryRule(Protocol):
    """A rule a manual glossary term entry must pass. Check returns its problems, or none."""

    def check(self, item: ManualGlossaryTermEntry) -> list[str]: ...


@dataclass
class ManualGlossaryTermEntryAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualGlossaryTermEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class ManualGlossaryTermEntryRequiredCategoryRule:
    message: str

    def check(self, item: ManualGlossaryTermEntry) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualGlossaryTermEntryLimitRangeRule:
    min: int
    max: int

    def check(self, item: ManualGlossaryTermEntry) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualGlossaryTermEntryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualGlossaryTermEntry) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ManualGlossaryTermEntryValidator:
    """Runs every rule of a manual glossary term entry."""

    rules: list[ManualGlossaryTermEntryRule]

    def validate(self, item: ManualGlossaryTermEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualGlossaryTermEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualGlossaryTermEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_glossary_term_entry_validator() -> ManualGlossaryTermEntryValidator:
    return ManualGlossaryTermEntryValidator(
        rules=[ManualGlossaryTermEntryAllowedLabelRule(allowed=["primary", "manual"]), ManualGlossaryTermEntryRequiredCategoryRule(message="manual glossary term entry needs this field"), ManualGlossaryTermEntryLimitRangeRule(min=64, max=120), ManualGlossaryTermEntryBatchSizeRangeRule(min=32, max=64)],
    )


class ManualGlossaryTermEntryStore(Protocol):
    """Keeps manual glossary term entries by code."""

    def find(self, code: str) -> ManualGlossaryTermEntry | None: ...

    def save(self, item: ManualGlossaryTermEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualGlossaryTermEntry]: ...


@dataclass
class MemoryManualGlossaryTermEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualGlossaryTermEntry]
    order: list[str]

    def find(self, code: str) -> ManualGlossaryTermEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualGlossaryTermEntry) -> None:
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

    def list(self) -> list[ManualGlossaryTermEntry]:
        out: list[ManualGlossaryTermEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_glossary_term_entry_store() -> ManualGlossaryTermEntryStore:
    return MemoryManualGlossaryTermEntryStore(items={}, order=[])


@dataclass
class CachedManualGlossaryTermEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualGlossaryTermEntryStore
    entries: dict[str, ManualGlossaryTermEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualGlossaryTermEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualGlossaryTermEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualGlossaryTermEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualGlossaryTermEntry]:
        return self.inner.list()


def new_cached_manual_glossary_term_entry_store(
    inner: MemoryManualGlossaryTermEntryStore,
    ttl: int,
    clock: Clock,
) -> ManualGlossaryTermEntryStore:
    return CachedManualGlossaryTermEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualGlossaryTermEntryQuery:
    """Selects manual glossary term entries. Empty fields match all."""

    category: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualGlossaryTermEntry) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualGlossaryTermEntry]) -> list[ManualGlossaryTermEntry]:
        matched: list[ManualGlossaryTermEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_glossary_term_entries(
    store: ManualGlossaryTermEntryStore,
    query: ManualGlossaryTermEntryQuery,
) -> list[ManualGlossaryTermEntry]:
    return query.apply(store.list())


@dataclass
class ManualGlossaryTermEntryView:
    """How screens and exports show a manual glossary term entry."""

    code_text: str
    label: str
    limit: str
    batch_size_text: str
    category: str
    job_id: str
    capacity: str
    unit_text: str
    status_label: str


def to_manual_glossary_term_entry_view(item: ManualGlossaryTermEntry) -> ManualGlossaryTermEntryView:
    return ManualGlossaryTermEntryView(
        code_text=item.code,
        label=item.label,
        limit=str(item.limit),
        batch_size_text=str(item.batch_size),
        category=item.category,
        job_id=truncate(item.job_id, 40),
        capacity=str(item.capacity),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_manual_glossary_term_entry_views(items: list[ManualGlossaryTermEntry]) -> list[ManualGlossaryTermEntryView]:
    views: list[ManualGlossaryTermEntryView] = []
    for item in items:
        views.append(to_manual_glossary_term_entry_view(item))
    return views


def sum_manual_glossary_term_entry_view(view: ManualGlossaryTermEntryView) -> float:
    parsed_limit = int(view.limit)
    parsed_batch_size = int(view.batch_size_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_limit) + float(parsed_batch_size) + float(parsed_capacity)


@dataclass
class ManualGlossaryTermEntryReport:
    """Totals of manual glossary term entries by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_manual_glossary_term_entry_report(
    title: str,
    items: list[ManualGlossaryTermEntry],
    clock: Clock,
) -> ManualGlossaryTermEntryReport:
    groups: dict[str, list[ManualGlossaryTermEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualGlossaryTermEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ManualGlossaryTermEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualGlossaryTermEntryWorkflow:
    """Moves manual glossary term entries through their life cycle and keeps a journal of what it did."""

    store: ManualGlossaryTermEntryStore
    validator: ManualGlossaryTermEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual glossary term entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualGlossaryTermEntryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual glossary term entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualGlossaryTermEntryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_manual_glossary_term_entry_workflow(
    store: ManualGlossaryTermEntryStore,
    clock: Clock,
) -> ManualGlossaryTermEntryWorkflow:
    return ManualGlossaryTermEntryWorkflow(
        store=store,
        validator=default_manual_glossary_term_entry_validator(),
        clock=clock,
        journal=[],
    )


def probe_manual_glossary_term_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-glossary-term-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_glossary_term_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_glossary_term_entry_code(code: str) -> str:
    """Puts a manual glossary term entry code in its canonical MGTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MGTE-"):
        return clean
    return f"MGTE-{clean.replace(' ', '-')}"


def manual_glossary_term_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26587.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26587.0:
            break
        spent += amount
        accepted += 1
    return accepted
