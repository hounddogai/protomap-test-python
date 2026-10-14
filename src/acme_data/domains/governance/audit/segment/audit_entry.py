"""Audit entries: the record, its validation rules, stores, workflow, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.request.weighted_audit_forecast import (
    WeightedAuditForecast,
    weighted_audit_forecast_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AuditEntryStatus(StrEnum):
    """Where a audit entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AuditEntry:
    """One audit entry, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    owner_id: str
    summary: str
    status: AuditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AuditEntryStatus) -> bool:
        match self.status:
            case AuditEntryStatus.OPEN:
                return next_ == AuditEntryStatus.REOPENED
            case AuditEntryStatus.IN_REVIEW:
                match next_:
                    case AuditEntryStatus.REOPENED | AuditEntryStatus.ARCHIVED:
                        return True
                return False
            case AuditEntryStatus.RESOLVED:
                match next_:
                    case AuditEntryStatus.REOPENED | AuditEntryStatus.ARCHIVED:
                        return True
                return False
            case AuditEntryStatus.REOPENED:
                match next_:
                    case AuditEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> AuditEntry:
        return AuditEntry(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_entry(code: str, name: str) -> AuditEntry:
    """Starts a audit entry in status open."""
    return AuditEntry(code=code, name=name, sample_rate=0.0, owner_id="", summary="", status=AuditEntryStatus.OPEN)


class AuditEntryRule(Protocol):
    """A rule a audit entry must pass. Check returns its problems, or none."""

    def check(self, item: AuditEntry) -> list[str]: ...


@dataclass
class AuditEntryCodeLengthRule:
    max_length: int

    def check(self, item: AuditEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AuditEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class AuditEntryRequiredOwnerIdRule:
    message: str

    def check(self, item: AuditEntry) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditEntryValidator:
    """Runs every rule of a audit entry."""

    rules: list[AuditEntryRule]

    def validate(self, item: AuditEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_entry_validator() -> AuditEntryValidator:
    return AuditEntryValidator(
        rules=[AuditEntryCodeLengthRule(max_length=1000), AuditEntryAllowedCodeRule(allowed=["manual", "tiered"]), AuditEntryRequiredOwnerIdRule(message="audit entry needs a value")],
    )


class AuditEntryStore(Protocol):
    """Keeps audit entries by code."""

    def find(self, code: str) -> AuditEntry | None: ...

    def save(self, item: AuditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditEntry]: ...


@dataclass
class MemoryAuditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditEntry]
    order: list[str]

    def find(self, code: str) -> AuditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditEntry) -> None:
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

    def list(self) -> list[AuditEntry]:
        out: list[AuditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_entry_store() -> AuditEntryStore:
    return MemoryAuditEntryStore(items={}, order=[])


@dataclass
class CachedAuditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditEntryStore
    entries: dict[str, AuditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditEntry]:
        return self.inner.list()


def new_cached_audit_entry_store(inner: MemoryAuditEntryStore, ttl: int, clock: Clock) -> AuditEntryStore:
    return CachedAuditEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditEntryQuery:
    """Selects audit entries. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditEntry]) -> list[AuditEntry]:
        matched: list[AuditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_entries(store: AuditEntryStore, query: AuditEntryQuery) -> list[AuditEntry]:
    return query.apply(store.list())


@dataclass
class AuditEntryCoordinator:
    """Moves audit entries through their life cycle and keeps a journal of what it did."""

    store: AuditEntryStore
    validator: AuditEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditEntryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditEntryStatus.ARCHIVED)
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


def new_audit_entry_coordinator(store: AuditEntryStore, clock: Clock) -> AuditEntryCoordinator:
    return AuditEntryCoordinator(store=store, validator=default_audit_entry_validator(), clock=clock, journal=[])


def merge_audit_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_audit_entry(score: float) -> str:
    """Names the band a audit entry score falls in."""
    if score < 66.1:
        return "high"
    if score < 92.8:
        return "low"
    return "medium"


def audit_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_audit_entry_code(code: str) -> str:
    """Puts a audit entry code in its canonical AE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AE-"):
        return clean
    return f"AE-{clean.replace(' ', '-')}"


def summarize_weighted_audit_forecasts_for_entry(items: list[WeightedAuditForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_audit_entries_from_forecast(items: list[WeightedAuditForecast]) -> list[AuditEntry]:
    out: list[AuditEntry] = []
    for item in items:
        derived = new_audit_entry(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_audit_entry(item: AuditEntry) -> float:
    return weighted_audit_forecast_weight(5, True)
