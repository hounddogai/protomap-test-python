"""Scheduled notebook ledgers: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.profile.regional_cell_run_profile import (
    RegionalCellRunProfile,
    regional_cell_run_profile_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledNotebookLedgerStatus(StrEnum):
    """Where a scheduled notebook ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledNotebookLedger:
    """A scheduled notebook ledger. Its code is unique within a tenant."""

    code: str
    name: str
    bytes_scanned: int
    model_id: str
    watermark: int
    channel: str
    window_days: int
    sequence: int
    ceiling: float
    status: ScheduledNotebookLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledNotebookLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledNotebookLedgerStatus) -> bool:
        match self.status:
            case ScheduledNotebookLedgerStatus.DRAFT:
                match next_:
                    case ScheduledNotebookLedgerStatus.SUSPENDED | ScheduledNotebookLedgerStatus.CLOSED:
                        return True
                return False
            case ScheduledNotebookLedgerStatus.PENDING:
                match next_:
                    case ScheduledNotebookLedgerStatus.ACTIVE | ScheduledNotebookLedgerStatus.SUSPENDED:
                        return True
                return False
            case ScheduledNotebookLedgerStatus.ACTIVE:
                match next_:
                    case ScheduledNotebookLedgerStatus.SUSPENDED:
                        return True
                return False
            case ScheduledNotebookLedgerStatus.SUSPENDED:
                return next_ == ScheduledNotebookLedgerStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledNotebookLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled notebook ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled notebook ledger'} {self.code}"

    def net_value(self) -> float:
        return round(self.ceiling - float(self.watermark), 2)

    def copy(self) -> ScheduledNotebookLedger:
        return ScheduledNotebookLedger(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            model_id=self.model_id,
            watermark=self.watermark,
            channel=self.channel,
            window_days=self.window_days,
            sequence=self.sequence,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_notebook_ledger(code: str, name: str) -> ScheduledNotebookLedger:
    """Starts a scheduled notebook ledger in status draft."""
    return ScheduledNotebookLedger(
        code=code,
        name=name,
        bytes_scanned=0,
        model_id="",
        watermark=0,
        channel="",
        window_days=0,
        sequence=0,
        ceiling=0.0,
        status=ScheduledNotebookLedgerStatus.DRAFT,
    )


class ScheduledNotebookLedgerRule(Protocol):
    """A rule a scheduled notebook ledger must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledNotebookLedger) -> list[str]: ...


@dataclass
class ScheduledNotebookLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledNotebookLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledNotebookLedgerChannelLengthRule:
    max_length: int

    def check(self, item: ScheduledNotebookLedger) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledNotebookLedgerWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledNotebookLedger) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledNotebookLedgerValidator:
    """Runs every rule of a scheduled notebook ledger."""

    rules: list[ScheduledNotebookLedgerRule]

    def validate(self, item: ScheduledNotebookLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledNotebookLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledNotebookLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_notebook_ledger_validator() -> ScheduledNotebookLedgerValidator:
    return ScheduledNotebookLedgerValidator(
        rules=[ScheduledNotebookLedgerCodeLengthRule(max_length=1000), ScheduledNotebookLedgerChannelLengthRule(max_length=3600), ScheduledNotebookLedgerWindowDaysRangeRule(min=120, max=3600)],
    )


class ScheduledNotebookLedgerStore(Protocol):
    """Keeps scheduled notebook ledgers by code."""

    def find(self, code: str) -> ScheduledNotebookLedger | None: ...

    def save(self, item: ScheduledNotebookLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledNotebookLedger]: ...


@dataclass
class MemoryScheduledNotebookLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledNotebookLedger]
    order: list[str]

    def find(self, code: str) -> ScheduledNotebookLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledNotebookLedger) -> None:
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

    def list(self) -> list[ScheduledNotebookLedger]:
        out: list[ScheduledNotebookLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_notebook_ledger_store() -> ScheduledNotebookLedgerStore:
    return MemoryScheduledNotebookLedgerStore(items={}, order=[])


@dataclass
class CachedScheduledNotebookLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledNotebookLedgerStore
    entries: dict[str, ScheduledNotebookLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledNotebookLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledNotebookLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledNotebookLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledNotebookLedger]:
        return self.inner.list()


def new_cached_scheduled_notebook_ledger_store(
    inner: MemoryScheduledNotebookLedgerStore,
    ttl: int,
    clock: Clock,
) -> ScheduledNotebookLedgerStore:
    return CachedScheduledNotebookLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledNotebookLedgerQuery:
    """Selects scheduled notebook ledgers. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledNotebookLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledNotebookLedger]) -> list[ScheduledNotebookLedger]:
        matched: list[ScheduledNotebookLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_notebook_ledgers(
    store: ScheduledNotebookLedgerStore,
    query: ScheduledNotebookLedgerQuery,
) -> list[ScheduledNotebookLedger]:
    return query.apply(store.list())


@dataclass
class ScheduledNotebookLedgerView:
    """How screens and exports show a scheduled notebook ledger."""

    code: str
    name_text: str
    bytes_scanned: str
    model_id: str
    watermark_text: str
    channel: str
    window_days: str
    sequence_text: str
    ceiling_text: str
    status_label: str


def to_scheduled_notebook_ledger_view(item: ScheduledNotebookLedger) -> ScheduledNotebookLedgerView:
    return ScheduledNotebookLedgerView(
        code=item.code,
        name_text=truncate(item.name, 40),
        bytes_scanned=str(item.bytes_scanned),
        model_id=item.model_id,
        watermark_text=str(item.watermark),
        channel=item.channel,
        window_days=str(item.window_days),
        sequence_text=str(item.sequence),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_notebook_ledger_views(items: list[ScheduledNotebookLedger]) -> list[ScheduledNotebookLedgerView]:
    views: list[ScheduledNotebookLedgerView] = []
    for item in items:
        views.append(to_scheduled_notebook_ledger_view(item))
    return views


def sum_scheduled_notebook_ledger_view(view: ScheduledNotebookLedgerView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_watermark = int(view.watermark_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_bytes_scanned) + float(parsed_watermark) + float(parsed_window_days)


@dataclass
class ScheduledNotebookLedgerService:
    """Moves scheduled notebook ledgers through their life cycle and keeps a journal of what it did."""

    store: ScheduledNotebookLedgerStore
    validator: ScheduledNotebookLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled notebook ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledNotebookLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled notebook ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledNotebookLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_notebook_ledger_service(
    store: ScheduledNotebookLedgerStore,
    clock: Clock,
) -> ScheduledNotebookLedgerService:
    return ScheduledNotebookLedgerService(
        store=store,
        validator=default_scheduled_notebook_ledger_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_notebook_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def scheduled_notebook_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_scheduled_notebook_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_notebook_ledger(score: float) -> str:
    """Names the band a scheduled notebook ledger score falls in."""
    if score < 1.1:
        return "ok"
    if score < 24.7:
        return "low"
    return "high"


def summarize_regional_cell_run_profiles_for_ledger(items: list[RegionalCellRunProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_notebook_ledgers_from_profile(
    items: list[RegionalCellRunProfile],
) -> list[ScheduledNotebookLedger]:
    out: list[ScheduledNotebookLedger] = []
    for item in items:
        derived = new_scheduled_notebook_ledger(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def score_scheduled_notebook_ledger(item: ScheduledNotebookLedger) -> str:
    return regional_cell_run_profile_bucket(item.net_value())
