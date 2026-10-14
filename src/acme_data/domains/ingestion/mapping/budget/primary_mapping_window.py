"""Primary mapping windows: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.mapping.primary_throttle_entry import PrimaryThrottleEntry
from acme_data.domains.ingestion.throttle.mapping.throttle_mapping import classify_throttle_mapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryMappingWindowStatus(StrEnum):
    """Where a primary mapping window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryMappingWindow:
    """The record of a primary mapping window and its current status."""

    code: str
    title: str
    expires_at: int
    accuracy: float
    approved: bool
    row_count: int
    sample_rate: float
    status: PrimaryMappingWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMappingWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMappingWindowStatus) -> bool:
        match self.status:
            case PrimaryMappingWindowStatus.NEW:
                match next_:
                    case PrimaryMappingWindowStatus.QUEUED | PrimaryMappingWindowStatus.DONE:
                        return True
                return False
            case PrimaryMappingWindowStatus.QUEUED:
                match next_:
                    case PrimaryMappingWindowStatus.DONE:
                        return True
                return False
            case PrimaryMappingWindowStatus.RUNNING:
                match next_:
                    case PrimaryMappingWindowStatus.DONE | PrimaryMappingWindowStatus.FAILED:
                        return True
                return False
            case PrimaryMappingWindowStatus.DONE:
                return next_ == PrimaryMappingWindowStatus.FAILED
        return False

    def move_to(self, next_: PrimaryMappingWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary mapping window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy + float(self.row_count), 2)

    def copy(self) -> PrimaryMappingWindow:
        return PrimaryMappingWindow(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            accuracy=self.accuracy,
            approved=self.approved,
            row_count=self.row_count,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_mapping_window(code: str, title: str) -> PrimaryMappingWindow:
    """Starts a primary mapping window in status new."""
    return PrimaryMappingWindow(
        code=code,
        title=title,
        expires_at=0,
        accuracy=0.0,
        approved=False,
        row_count=0,
        sample_rate=0.0,
        status=PrimaryMappingWindowStatus.NEW,
    )


class PrimaryMappingWindowRule(Protocol):
    """A rule a primary mapping window must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMappingWindow) -> list[str]: ...


@dataclass
class PrimaryMappingWindowRequiredCodeRule:
    message: str

    def check(self, item: PrimaryMappingWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMappingWindowApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryMappingWindow) -> list[str]:
        if item.approved and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryMappingWindowCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryMappingWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryMappingWindowRequiredTitleRule:
    message: str

    def check(self, item: PrimaryMappingWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMappingWindowCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryMappingWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryMappingWindowAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryMappingWindow) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryMappingWindowValidator:
    """Runs every rule of a primary mapping window."""

    rules: list[PrimaryMappingWindowRule]

    def validate(self, item: PrimaryMappingWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryMappingWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMappingWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_mapping_window_validator() -> PrimaryMappingWindowValidator:
    return PrimaryMappingWindowValidator(
        rules=[PrimaryMappingWindowRequiredCodeRule(message="primary mapping window needs this field"), PrimaryMappingWindowApprovedGuardRule(limit=32), PrimaryMappingWindowCodePrefixRule(prefix="REF"), PrimaryMappingWindowRequiredTitleRule(message="primary mapping window needs an entry"), PrimaryMappingWindowCodeLengthRule(max_length=86400), PrimaryMappingWindowAccuracyRangeRule(min=0.6, max=2157.6)],
    )


class PrimaryMappingWindowStore(Protocol):
    """Keeps primary mapping windows by code."""

    def find(self, code: str) -> PrimaryMappingWindow | None: ...

    def save(self, item: PrimaryMappingWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMappingWindow]: ...


@dataclass
class MemoryPrimaryMappingWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMappingWindow]
    order: list[str]

    def find(self, code: str) -> PrimaryMappingWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMappingWindow) -> None:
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

    def list(self) -> list[PrimaryMappingWindow]:
        out: list[PrimaryMappingWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_mapping_window_store() -> PrimaryMappingWindowStore:
    return MemoryPrimaryMappingWindowStore(items={}, order=[])


@dataclass
class CachedPrimaryMappingWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMappingWindowStore
    entries: dict[str, PrimaryMappingWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMappingWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMappingWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMappingWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMappingWindow]:
        return self.inner.list()


def new_cached_primary_mapping_window_store(
    inner: MemoryPrimaryMappingWindowStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMappingWindowStore:
    return CachedPrimaryMappingWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryMappingWindowQuery:
    """Selects primary mapping windows. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMappingWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMappingWindow]) -> list[PrimaryMappingWindow]:
        matched: list[PrimaryMappingWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_mapping_windows(
    store: PrimaryMappingWindowStore,
    query: PrimaryMappingWindowQuery,
) -> list[PrimaryMappingWindow]:
    return query.apply(store.list())


@dataclass
class PrimaryMappingWindowReport:
    """Totals of primary mapping windows by title."""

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


def build_primary_mapping_window_report(
    title: str,
    items: list[PrimaryMappingWindow],
    clock: Clock,
) -> PrimaryMappingWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryMappingWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryMappingWindowWorkflow:
    """Moves primary mapping windows through their life cycle and keeps a journal of what it did."""

    store: PrimaryMappingWindowStore
    validator: PrimaryMappingWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary mapping window {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryMappingWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary mapping window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryMappingWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_primary_mapping_window_workflow(
    store: PrimaryMappingWindowStore,
    clock: Clock,
) -> PrimaryMappingWindowWorkflow:
    return PrimaryMappingWindowWorkflow(
        store=store,
        validator=default_primary_mapping_window_validator(),
        clock=clock,
        journal=[],
    )


def primary_mapping_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_primary_mapping_window(score: float) -> str:
    """Names the band a primary mapping window score falls in."""
    if score < 5.1:
        return "ok"
    if score < 8.1:
        return "high"
    if score < 62.2:
        return "minimal"
    return "low"


def summarize_primary_throttle_entries_for_window(items: list[PrimaryThrottleEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_primary_mapping_windows_from_entry(items: list[PrimaryThrottleEntry]) -> list[PrimaryMappingWindow]:
    out: list[PrimaryMappingWindow] = []
    for item in items:
        derived = new_primary_mapping_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_primary_mapping_window(item: PrimaryMappingWindow) -> str:
    return classify_throttle_mapping(item.adjusted_exposure())
