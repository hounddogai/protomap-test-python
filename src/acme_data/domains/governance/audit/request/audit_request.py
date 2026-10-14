"""Audit requests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AuditRequestStatus(StrEnum):
    """Where a audit request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AuditRequest:
    """The record of a audit request and its current status."""

    code: str
    title: str
    notes: str
    updated_at: int
    schema_version: int
    status: AuditRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AuditRequestStatus) -> bool:
        match self.status:
            case AuditRequestStatus.CREATED:
                return next_ == AuditRequestStatus.VALIDATED or next_ == AuditRequestStatus.PUBLISHED
            case AuditRequestStatus.VALIDATED:
                match next_:
                    case AuditRequestStatus.PUBLISHED | AuditRequestStatus.RETIRED:
                        return True
                return False
            case AuditRequestStatus.PUBLISHED:
                return next_ == AuditRequestStatus.RETIRED
        return False

    def move_to(self, next_: AuditRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.updated_at) * float(self.schema_version), 2)

    def copy(self) -> AuditRequest:
        return AuditRequest(
            code=self.code,
            title=self.title,
            notes=self.notes,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_audit_request(code: str, title: str) -> AuditRequest:
    """Starts a audit request in status created."""
    return AuditRequest(
        code=code,
        title=title,
        notes="",
        updated_at=0,
        schema_version=0,
        status=AuditRequestStatus.CREATED,
    )


class AuditRequestRule(Protocol):
    """A rule a audit request must pass. Check returns its problems, or none."""

    def check(self, item: AuditRequest) -> list[str]: ...


@dataclass
class AuditRequestCodePrefixRule:
    prefix: str

    def check(self, item: AuditRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditRequestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AuditRequest) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class AuditRequestRequiredTitleRule:
    message: str

    def check(self, item: AuditRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditRequestValidator:
    """Runs every rule of a audit request."""

    rules: list[AuditRequestRule]

    def validate(self, item: AuditRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_request_validator() -> AuditRequestValidator:
    return AuditRequestValidator(
        rules=[AuditRequestCodePrefixRule(prefix="REF"), AuditRequestUpdatedAtRangeRule(min=120, max=255), AuditRequestRequiredTitleRule(message="audit request needs this field")],
    )


class AuditRequestStore(Protocol):
    """Keeps audit requests by code."""

    def find(self, code: str) -> AuditRequest | None: ...

    def save(self, item: AuditRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditRequest]: ...


@dataclass
class MemoryAuditRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditRequest]
    order: list[str]

    def find(self, code: str) -> AuditRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditRequest) -> None:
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

    def list(self) -> list[AuditRequest]:
        out: list[AuditRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_request_store() -> AuditRequestStore:
    return MemoryAuditRequestStore(items={}, order=[])


@dataclass
class CachedAuditRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditRequestStore
    entries: dict[str, AuditRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditRequest]:
        return self.inner.list()


def new_cached_audit_request_store(inner: MemoryAuditRequestStore, ttl: int, clock: Clock) -> AuditRequestStore:
    return CachedAuditRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditRequestQuery:
    """Selects audit requests. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditRequest]) -> list[AuditRequest]:
        matched: list[AuditRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_requests(store: AuditRequestStore, query: AuditRequestQuery) -> list[AuditRequest]:
    return query.apply(store.list())


@dataclass
class AuditRequestService:
    """Moves audit requests through their life cycle and keeps a journal of what it did."""

    store: AuditRequestStore
    validator: AuditRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit request {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditRequestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditRequestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_audit_request_service(store: AuditRequestStore, clock: Clock) -> AuditRequestService:
    return AuditRequestService(store=store, validator=default_audit_request_validator(), clock=clock, journal=[])


def audit_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_audit_request(score: float) -> str:
    """Names the band a audit request score falls in."""
    if score < 4.9:
        return "elevated"
    if score < 26.4:
        return "critical"
    if score < 62.1:
        return "medium"
    return "low"


def merge_audit_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
