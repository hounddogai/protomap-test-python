"""Weighted cursor requests: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.draft.connector_draft import normalize_connector_draft_code
from acme_data.domains.ingestion.connector.draft.connector_entry import ConnectorEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedCursorRequestStatus(StrEnum):
    """Where a weighted cursor request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedCursorRequest:
    """A weighted cursor request. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    budget: float
    owner_team: str
    accuracy: float
    bytes_scanned: int
    window_days: int
    ratio: float
    ends_at: int
    freshness_hours: int
    status: WeightedCursorRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCursorRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedCursorRequestStatus) -> bool:
        match self.status:
            case WeightedCursorRequestStatus.PLANNED:
                return next_ == WeightedCursorRequestStatus.COMPLETED
            case WeightedCursorRequestStatus.SCHEDULED:
                return next_ == WeightedCursorRequestStatus.IN_PROGRESS or next_ == WeightedCursorRequestStatus.CANCELLED
            case WeightedCursorRequestStatus.IN_PROGRESS:
                return next_ == WeightedCursorRequestStatus.CANCELLED
            case WeightedCursorRequestStatus.COMPLETED:
                match next_:
                    case WeightedCursorRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCursorRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cursor request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(self.accuracy - float(self.watermark), 2)

    def copy(self) -> WeightedCursorRequest:
        return WeightedCursorRequest(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            budget=self.budget,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            bytes_scanned=self.bytes_scanned,
            window_days=self.window_days,
            ratio=self.ratio,
            ends_at=self.ends_at,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_cursor_request(code: str, title: str) -> WeightedCursorRequest:
    """Starts a weighted cursor request in status planned."""
    return WeightedCursorRequest(
        code=code,
        title=title,
        watermark=0,
        budget=0.0,
        owner_team="",
        accuracy=0.0,
        bytes_scanned=0,
        window_days=0,
        ratio=0.0,
        ends_at=0,
        freshness_hours=0,
        status=WeightedCursorRequestStatus.PLANNED,
    )


class WeightedCursorRequestRule(Protocol):
    """A rule a weighted cursor request must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCursorRequest) -> list[str]: ...


@dataclass
class WeightedCursorRequestTitleLengthRule:
    max_length: int

    def check(self, item: WeightedCursorRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorRequestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: WeightedCursorRequest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorRequestRequiredCodeRule:
    message: str

    def check(self, item: WeightedCursorRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCursorRequestValidator:
    """Runs every rule of a weighted cursor request."""

    rules: list[WeightedCursorRequestRule]

    def validate(self, item: WeightedCursorRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCursorRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCursorRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cursor_request_validator() -> WeightedCursorRequestValidator:
    return WeightedCursorRequestValidator(
        rules=[WeightedCursorRequestTitleLengthRule(max_length=16), WeightedCursorRequestOwnerTeamLengthRule(max_length=32), WeightedCursorRequestRequiredCodeRule(message="weighted cursor request needs a value")],
    )


class WeightedCursorRequestStore(Protocol):
    """Keeps weighted cursor requests by code."""

    def find(self, code: str) -> WeightedCursorRequest | None: ...

    def save(self, item: WeightedCursorRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCursorRequest]: ...


@dataclass
class MemoryWeightedCursorRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCursorRequest]
    order: list[str]

    def find(self, code: str) -> WeightedCursorRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCursorRequest) -> None:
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

    def list(self) -> list[WeightedCursorRequest]:
        out: list[WeightedCursorRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cursor_request_store() -> WeightedCursorRequestStore:
    return MemoryWeightedCursorRequestStore(items={}, order=[])


@dataclass
class CachedWeightedCursorRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCursorRequestStore
    entries: dict[str, WeightedCursorRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCursorRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCursorRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCursorRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCursorRequest]:
        return self.inner.list()


def new_cached_weighted_cursor_request_store(
    inner: MemoryWeightedCursorRequestStore,
    ttl: int,
    clock: Clock,
) -> WeightedCursorRequestStore:
    return CachedWeightedCursorRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCursorRequestQuery:
    """Selects weighted cursor requests. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCursorRequest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCursorRequest]) -> list[WeightedCursorRequest]:
        matched: list[WeightedCursorRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cursor_requests(
    store: WeightedCursorRequestStore,
    query: WeightedCursorRequestQuery,
) -> list[WeightedCursorRequest]:
    return query.apply(store.list())


@dataclass
class WeightedCursorRequestReport:
    """Totals of weighted cursor requests by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_cursor_request_report(
    title: str,
    items: list[WeightedCursorRequest],
    clock: Clock,
) -> WeightedCursorRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCursorRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedCursorRequestDesk:
    """Moves weighted cursor requests through their life cycle and keeps a journal of what it did."""

    store: WeightedCursorRequestStore
    validator: WeightedCursorRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor request {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCursorRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCursorRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_cursor_request_desk(store: WeightedCursorRequestStore, clock: Clock) -> WeightedCursorRequestDesk:
    return WeightedCursorRequestDesk(
        store=store,
        validator=default_weighted_cursor_request_validator(),
        clock=clock,
        journal=[],
    )


def weighted_cursor_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def weighted_cursor_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29191.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29191.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_cursor_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_cursor_request_code(code: str) -> str:
    """Puts a weighted cursor request code in its canonical WCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCR-"):
        return clean
    return f"WCR-{clean.replace(' ', '-')}"


def summarize_connector_entries_for_request(items: list[ConnectorEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_cursor_requests_from_entry(items: list[ConnectorEntry]) -> list[WeightedCursorRequest]:
    out: list[WeightedCursorRequest] = []
    for item in items:
        derived = new_weighted_cursor_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_weighted_cursor_request(item: WeightedCursorRequest) -> str:
    return normalize_connector_draft_code(item.code)
