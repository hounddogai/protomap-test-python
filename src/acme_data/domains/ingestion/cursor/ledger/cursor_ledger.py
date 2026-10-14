"""Cursor ledgers: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.snapshot.global_cursor_milestone import global_cursor_milestone_weight
from acme_data.domains.ingestion.cursor.snapshot.pending_cursor_cycle import PendingCursorCycle
from acme_data.domains.ingestion.mapping.quota.mapping_ledger import MappingLedger
from acme_data.domains.ingestion.mapping.quota.mapping_quota import mapping_quota_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorLedgerStatus(StrEnum):
    """Where a cursor ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorLedger:
    """A cursor ledger. Its code is unique within a tenant."""

    code: str
    name: str
    accuracy: float
    notes: str
    null_ratio: float
    status: CursorLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorLedgerStatus) -> bool:
        match self.status:
            case CursorLedgerStatus.CREATED:
                match next_:
                    case CursorLedgerStatus.PUBLISHED:
                        return True
                return False
            case CursorLedgerStatus.VALIDATED:
                return next_ == CursorLedgerStatus.PUBLISHED or next_ == CursorLedgerStatus.RETIRED
            case CursorLedgerStatus.PUBLISHED:
                return next_ == CursorLedgerStatus.RETIRED
        return False

    def move_to(self, next_: CursorLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cursor ledger'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.null_ratio + self.accuracy, 2)

    def copy(self) -> CursorLedger:
        return CursorLedger(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            notes=self.notes,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_ledger(code: str, name: str) -> CursorLedger:
    """Starts a cursor ledger in status created."""
    return CursorLedger(
        code=code,
        name=name,
        accuracy=0.0,
        notes="",
        null_ratio=0.0,
        status=CursorLedgerStatus.CREATED,
    )


class CursorLedgerRule(Protocol):
    """A rule a cursor ledger must pass. Check returns its problems, or none."""

    def check(self, item: CursorLedger) -> list[str]: ...


@dataclass
class CursorLedgerNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CursorLedger) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorLedgerRequiredNameRule:
    message: str

    def check(self, item: CursorLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorLedgerRequiredCodeRule:
    message: str

    def check(self, item: CursorLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorLedgerNameLengthRule:
    max_length: int

    def check(self, item: CursorLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorLedgerNotesLengthRule:
    max_length: int

    def check(self, item: CursorLedger) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorLedgerAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CursorLedger) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class CursorLedgerValidator:
    """Runs every rule of a cursor ledger."""

    rules: list[CursorLedgerRule]

    def validate(self, item: CursorLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_ledger_validator() -> CursorLedgerValidator:
    return CursorLedgerValidator(
        rules=[CursorLedgerNullRatioRangeRule(min=8.5, max=1766.9), CursorLedgerRequiredNameRule(message="cursor ledger needs a value"), CursorLedgerRequiredCodeRule(message="cursor ledger needs this field"), CursorLedgerNameLengthRule(max_length=3600), CursorLedgerNotesLengthRule(max_length=32), CursorLedgerAccuracyRangeRule(min=4.3, max=2933.2)],
    )


class CursorLedgerStore(Protocol):
    """Keeps cursor ledgers by code."""

    def find(self, code: str) -> CursorLedger | None: ...

    def save(self, item: CursorLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorLedger]: ...


@dataclass
class MemoryCursorLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorLedger]
    order: list[str]

    def find(self, code: str) -> CursorLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorLedger) -> None:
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

    def list(self) -> list[CursorLedger]:
        out: list[CursorLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_ledger_store() -> CursorLedgerStore:
    return MemoryCursorLedgerStore(items={}, order=[])


@dataclass
class CachedCursorLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorLedgerStore
    entries: dict[str, CursorLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorLedger]:
        return self.inner.list()


def new_cached_cursor_ledger_store(inner: MemoryCursorLedgerStore, ttl: int, clock: Clock) -> CursorLedgerStore:
    return CachedCursorLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorLedgerQuery:
    """Selects cursor ledgers. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorLedger]) -> list[CursorLedger]:
        matched: list[CursorLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_ledgers(store: CursorLedgerStore, query: CursorLedgerQuery) -> list[CursorLedger]:
    return query.apply(store.list())


@dataclass
class CursorLedgerView:
    """How screens and exports show a cursor ledger."""

    code: str
    name_text: str
    accuracy: str
    notes: str
    null_ratio: str
    status_label: str


def to_cursor_ledger_view(item: CursorLedger) -> CursorLedgerView:
    return CursorLedgerView(
        code=item.code,
        name_text=item.name,
        accuracy=format(item.accuracy, ".2f"),
        notes=item.notes,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_ledger_views(items: list[CursorLedger]) -> list[CursorLedgerView]:
    views: list[CursorLedgerView] = []
    for item in items:
        views.append(to_cursor_ledger_view(item))
    return views


def sum_cursor_ledger_view(view: CursorLedgerView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_accuracy + parsed_null_ratio


@dataclass
class CursorLedgerReport:
    """Totals of cursor ledgers by name."""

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


def build_cursor_ledger_report(title: str, items: list[CursorLedger], clock: Clock) -> CursorLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CursorLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorLedgerWorkflow:
    """Moves cursor ledgers through their life cycle and keeps a journal of what it did."""

    store: CursorLedgerStore
    validator: CursorLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_cursor_ledger_workflow(store: CursorLedgerStore, clock: Clock) -> CursorLedgerWorkflow:
    return CursorLedgerWorkflow(store=store, validator=default_cursor_ledger_validator(), clock=clock, journal=[])


def classify_cursor_ledger(score: float) -> str:
    """Names the band a cursor ledger score falls in."""
    if score < 71.4:
        return "medium"
    if score < 75.2:
        return "watch"
    if score < 88.9:
        return "low"
    if score < 94.7:
        return "critical"
    return "high"


def normalize_cursor_ledger_code(code: str) -> str:
    """Puts a cursor ledger code in its canonical CL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CL-"):
        return clean
    return f"CL-{clean.replace(' ', '-')}"


def merge_cursor_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_cursor_cycles_for_ledger(items: list[PendingCursorCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_cursor_ledgers_from_cycle(items: list[PendingCursorCycle]) -> list[CursorLedger]:
    out: list[CursorLedger] = []
    for item in items:
        derived = new_cursor_ledger(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_cursor_ledger(item: CursorLedger) -> float:
    return global_cursor_milestone_weight(9, True)


def summarize_mapping_ledgers_for_ledger(items: list[MappingLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cursor_ledgers_from_ledger(items: list[MappingLedger]) -> list[CursorLedger]:
    out: list[CursorLedger] = []
    for item in items:
        derived = new_cursor_ledger(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_cursor_ledger(item: CursorLedger) -> str:
    return mapping_quota_bucket(item.effective_exposure())
