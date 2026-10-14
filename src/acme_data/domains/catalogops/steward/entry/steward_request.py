"""Steward requests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StewardRequestStatus(StrEnum):
    """Where a steward request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StewardRequest:
    """A steward request. Its code is unique within a tenant."""

    code: str
    label: str
    ends_at: int
    budget: float
    column: str
    reviewer: str
    archived: bool
    timezone: str
    version: int
    status: StewardRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StewardRequestStatus) -> bool:
        match self.status:
            case StewardRequestStatus.IDLE:
                return next_ == StewardRequestStatus.WARMING or next_ == StewardRequestStatus.DRAINING
            case StewardRequestStatus.WARMING:
                match next_:
                    case StewardRequestStatus.READY | StewardRequestStatus.DRAINING:
                        return True
                return False
            case StewardRequestStatus.READY:
                match next_:
                    case StewardRequestStatus.DRAINING | StewardRequestStatus.STOPPED:
                        return True
                return False
            case StewardRequestStatus.DRAINING:
                match next_:
                    case StewardRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'steward request'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.version) + float(self.ends_at), 2)

    def copy(self) -> StewardRequest:
        return StewardRequest(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            budget=self.budget,
            column=self.column,
            reviewer=self.reviewer,
            archived=self.archived,
            timezone=self.timezone,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_request(code: str, label: str) -> StewardRequest:
    """Starts a steward request in status idle."""
    return StewardRequest(
        code=code,
        label=label,
        ends_at=0,
        budget=0.0,
        column="",
        reviewer="",
        archived=False,
        timezone="",
        version=0,
        status=StewardRequestStatus.IDLE,
    )


class StewardRequestRule(Protocol):
    """A rule a steward request must pass. Check returns its problems, or none."""

    def check(self, item: StewardRequest) -> list[str]: ...


@dataclass
class StewardRequestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StewardRequest) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class StewardRequestRequiredReviewerRule:
    message: str

    def check(self, item: StewardRequest) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRequestRequiredColumnRule:
    message: str

    def check(self, item: StewardRequest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRequestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StewardRequest) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardRequestRequiredLabelRule:
    message: str

    def check(self, item: StewardRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRequestArchivedGuardRule:
    limit: int

    def check(self, item: StewardRequest) -> list[str]:
        if item.archived and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class StewardRequestValidator:
    """Runs every rule of a steward request."""

    rules: list[StewardRequestRule]

    def validate(self, item: StewardRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_request_validator() -> StewardRequestValidator:
    return StewardRequestValidator(
        rules=[StewardRequestEndsAtRangeRule(min=120, max=86400), StewardRequestRequiredReviewerRule(message="steward request needs an entry"), StewardRequestRequiredColumnRule(message="steward request needs a value"), StewardRequestBudgetRangeRule(min=1.1, max=3794.2), StewardRequestRequiredLabelRule(message="steward request needs this field"), StewardRequestArchivedGuardRule(limit=255)],
    )


class StewardRequestStore(Protocol):
    """Keeps steward requests by code."""

    def find(self, code: str) -> StewardRequest | None: ...

    def save(self, item: StewardRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardRequest]: ...


@dataclass
class MemoryStewardRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardRequest]
    order: list[str]

    def find(self, code: str) -> StewardRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardRequest) -> None:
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

    def list(self) -> list[StewardRequest]:
        out: list[StewardRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_request_store() -> StewardRequestStore:
    return MemoryStewardRequestStore(items={}, order=[])


@dataclass
class CachedStewardRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardRequestStore
    entries: dict[str, StewardRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardRequest]:
        return self.inner.list()


def new_cached_steward_request_store(
    inner: MemoryStewardRequestStore,
    ttl: int,
    clock: Clock,
) -> StewardRequestStore:
    return CachedStewardRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardRequestQuery:
    """Selects steward requests. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardRequest]) -> list[StewardRequest]:
        matched: list[StewardRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_requests(store: StewardRequestStore, query: StewardRequestQuery) -> list[StewardRequest]:
    return query.apply(store.list())


@dataclass
class StewardRequestView:
    """How screens and exports show a steward request."""

    code: str
    label_text: str
    ends_at: str
    budget_text: str
    column: str
    reviewer: str
    archived_text: str
    timezone_text: str
    version_text: str
    status_label: str


def to_steward_request_view(item: StewardRequest) -> StewardRequestView:
    return StewardRequestView(
        code=item.code,
        label_text=truncate(item.label, 80),
        ends_at=str(item.ends_at),
        budget_text=format(item.budget, ".2f"),
        column=item.column,
        reviewer=item.reviewer,
        archived_text=f"{item.archived}",
        timezone_text=truncate(item.timezone, 120),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_steward_request_views(items: list[StewardRequest]) -> list[StewardRequestView]:
    views: list[StewardRequestView] = []
    for item in items:
        views.append(to_steward_request_view(item))
    return views


def sum_steward_request_view(view: StewardRequestView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_budget = float(view.budget_text)
    parsed_version = int(view.version_text)
    return float(parsed_ends_at) + parsed_budget + float(parsed_version)


@dataclass
class StewardRequestWorkflow:
    """Moves steward requests through their life cycle and keeps a journal of what it did."""

    store: StewardRequestStore
    validator: StewardRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward request {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_steward_request_workflow(store: StewardRequestStore, clock: Clock) -> StewardRequestWorkflow:
    return StewardRequestWorkflow(
        store=store,
        validator=default_steward_request_validator(),
        clock=clock,
        journal=[],
    )


def steward_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def steward_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_steward_request(score: float) -> str:
    """Names the band a steward request score falls in."""
    if score < 39.4:
        return "high"
    if score < 42.4:
        return "low"
    if score < 57.8:
        return "medium"
    return "critical"
