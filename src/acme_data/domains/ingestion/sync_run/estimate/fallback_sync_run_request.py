"""Fallback sync run requests: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.exception.cursor_record import CursorRecord
from acme_data.domains.ingestion.cursor.exception.fallback_cursor_exception import fallback_cursor_exception_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class FallbackSyncRunRequestStatus(StrEnum):
    """Where a fallback sync run request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackSyncRunRequest:
    """A fallback sync run request as the sync run team keeps it."""

    code: str
    title: str
    visible: bool
    tags: list[str]
    reviewer: str
    limit: int
    revision: int
    checksum: str
    cost: float
    status: FallbackSyncRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSyncRunRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackSyncRunRequestStatus) -> bool:
        match self.status:
            case FallbackSyncRunRequestStatus.DRAFT:
                return next_ == FallbackSyncRunRequestStatus.PENDING
            case FallbackSyncRunRequestStatus.PENDING:
                return next_ == FallbackSyncRunRequestStatus.ACTIVE
            case FallbackSyncRunRequestStatus.ACTIVE:
                match next_:
                    case FallbackSyncRunRequestStatus.SUSPENDED | FallbackSyncRunRequestStatus.CLOSED:
                        return True
                return False
            case FallbackSyncRunRequestStatus.SUSPENDED:
                match next_:
                    case FallbackSyncRunRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackSyncRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback sync run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.revision) - self.cost, 2)

    def copy(self) -> FallbackSyncRunRequest:
        return FallbackSyncRunRequest(
            code=self.code,
            title=self.title,
            visible=self.visible,
            tags=self.tags,
            reviewer=self.reviewer,
            limit=self.limit,
            revision=self.revision,
            checksum=self.checksum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_sync_run_request(code: str, title: str) -> FallbackSyncRunRequest:
    """Starts a fallback sync run request in status draft."""
    return FallbackSyncRunRequest(
        code=code,
        title=title,
        visible=False,
        tags=[],
        reviewer="",
        limit=0,
        revision=0,
        checksum="",
        cost=0.0,
        status=FallbackSyncRunRequestStatus.DRAFT,
    )


class FallbackSyncRunRequestRule(Protocol):
    """A rule a fallback sync run request must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSyncRunRequest) -> list[str]: ...


@dataclass
class FallbackSyncRunRequestVisibleGuardRule:
    limit: int

    def check(self, item: FallbackSyncRunRequest) -> list[str]:
        if item.visible and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while visible"]
        return []


@dataclass
class FallbackSyncRunRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackSyncRunRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class FallbackSyncRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: FallbackSyncRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSyncRunRequestValidator:
    """Runs every rule of a fallback sync run request."""

    rules: list[FallbackSyncRunRequestRule]

    def validate(self, item: FallbackSyncRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackSyncRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSyncRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_sync_run_request_validator() -> FallbackSyncRunRequestValidator:
    return FallbackSyncRunRequestValidator(
        rules=[FallbackSyncRunRequestVisibleGuardRule(limit=16), FallbackSyncRunRequestAllowedCodeRule(allowed=[]), FallbackSyncRunRequestCodeLengthRule(max_length=64)],
    )


class FallbackSyncRunRequestStore(Protocol):
    """Keeps fallback sync run requests by code."""

    def find(self, code: str) -> FallbackSyncRunRequest | None: ...

    def save(self, item: FallbackSyncRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackSyncRunRequest]: ...


@dataclass
class MemoryFallbackSyncRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackSyncRunRequest]
    order: list[str]

    def find(self, code: str) -> FallbackSyncRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackSyncRunRequest) -> None:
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

    def list(self) -> list[FallbackSyncRunRequest]:
        out: list[FallbackSyncRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_sync_run_request_store() -> FallbackSyncRunRequestStore:
    return MemoryFallbackSyncRunRequestStore(items={}, order=[])


@dataclass
class CachedFallbackSyncRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackSyncRunRequestStore
    entries: dict[str, FallbackSyncRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackSyncRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackSyncRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackSyncRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackSyncRunRequest]:
        return self.inner.list()


def new_cached_fallback_sync_run_request_store(
    inner: MemoryFallbackSyncRunRequestStore,
    ttl: int,
    clock: Clock,
) -> FallbackSyncRunRequestStore:
    return CachedFallbackSyncRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackSyncRunRequestQuery:
    """Selects fallback sync run requests. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackSyncRunRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackSyncRunRequest]) -> list[FallbackSyncRunRequest]:
        matched: list[FallbackSyncRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_sync_run_requests(
    store: FallbackSyncRunRequestStore,
    query: FallbackSyncRunRequestQuery,
) -> list[FallbackSyncRunRequest]:
    return query.apply(store.list())


@dataclass
class FallbackSyncRunRequestView:
    """How screens and exports show a fallback sync run request."""

    code: str
    title_text: str
    visible_text: str
    reviewer: str
    limit: str
    revision_text: str
    checksum_text: str
    cost: str
    status_label: str


def to_fallback_sync_run_request_view(item: FallbackSyncRunRequest) -> FallbackSyncRunRequestView:
    return FallbackSyncRunRequestView(
        code=item.code,
        title_text=truncate(item.title, 64),
        visible_text=f"{item.visible}",
        reviewer=item.reviewer,
        limit=str(item.limit),
        revision_text=str(item.revision),
        checksum_text=item.checksum,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_sync_run_request_views(items: list[FallbackSyncRunRequest]) -> list[FallbackSyncRunRequestView]:
    views: list[FallbackSyncRunRequestView] = []
    for item in items:
        views.append(to_fallback_sync_run_request_view(item))
    return views


def sum_fallback_sync_run_request_view(view: FallbackSyncRunRequestView) -> float:
    parsed_limit = int(view.limit)
    parsed_revision = int(view.revision_text)
    parsed_cost = float(view.cost)
    return float(parsed_limit) + float(parsed_revision) + parsed_cost


@dataclass
class FallbackSyncRunRequestService:
    """Moves fallback sync run requests through their life cycle and keeps a journal of what it did."""

    store: FallbackSyncRunRequestStore
    validator: FallbackSyncRunRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback sync run request {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackSyncRunRequestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback sync run request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackSyncRunRequestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_fallback_sync_run_request_service(
    store: FallbackSyncRunRequestStore,
    clock: Clock,
) -> FallbackSyncRunRequestService:
    return FallbackSyncRunRequestService(
        store=store,
        validator=default_fallback_sync_run_request_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_sync_run_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_sync_run_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cursor_records_for_request(items: list[CursorRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_fallback_sync_run_requests_from_record(items: list[CursorRecord]) -> list[FallbackSyncRunRequest]:
    out: list[FallbackSyncRunRequest] = []
    for item in items:
        derived = new_fallback_sync_run_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_fallback_sync_run_request(item: FallbackSyncRunRequest) -> str:
    return fallback_cursor_exception_bucket(item.net_total())
