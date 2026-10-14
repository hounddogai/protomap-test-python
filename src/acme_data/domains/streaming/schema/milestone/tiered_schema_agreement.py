"""Tiered schema agreements: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class TieredSchemaAgreementStatus(StrEnum):
    """Where a tiered schema agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredSchemaAgreement:
    """A tiered schema agreement. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    approved: bool
    ceiling: float
    accuracy: float
    updated_at: int
    status: TieredSchemaAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaAgreementStatus) -> bool:
        match self.status:
            case TieredSchemaAgreementStatus.NEW:
                return next_ == TieredSchemaAgreementStatus.DONE
            case TieredSchemaAgreementStatus.QUEUED:
                return next_ == TieredSchemaAgreementStatus.RUNNING or next_ == TieredSchemaAgreementStatus.FAILED
            case TieredSchemaAgreementStatus.RUNNING:
                return next_ == TieredSchemaAgreementStatus.DONE
            case TieredSchemaAgreementStatus.DONE:
                match next_:
                    case TieredSchemaAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSchemaAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) * self.accuracy, 2)

    def copy(self) -> TieredSchemaAgreement:
        return TieredSchemaAgreement(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            approved=self.approved,
            ceiling=self.ceiling,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_schema_agreement(code: str, title: str) -> TieredSchemaAgreement:
    """Starts a tiered schema agreement in status new."""
    return TieredSchemaAgreement(
        code=code,
        title=title,
        attempts=0,
        approved=False,
        ceiling=0.0,
        accuracy=0.0,
        updated_at=0,
        status=TieredSchemaAgreementStatus.NEW,
    )


class TieredSchemaAgreementRule(Protocol):
    """A rule a tiered schema agreement must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaAgreement) -> list[str]: ...


@dataclass
class TieredSchemaAgreementCodePrefixRule:
    prefix: str

    def check(self, item: TieredSchemaAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredSchemaAgreementTitleLengthRule:
    max_length: int

    def check(self, item: TieredSchemaAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaAgreementAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TieredSchemaAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class TieredSchemaAgreementRequiredCodeRule:
    message: str

    def check(self, item: TieredSchemaAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaAgreementAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: TieredSchemaAgreement) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSchemaAgreementValidator:
    """Runs every rule of a tiered schema agreement."""

    rules: list[TieredSchemaAgreementRule]

    def validate(self, item: TieredSchemaAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSchemaAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_agreement_validator() -> TieredSchemaAgreementValidator:
    return TieredSchemaAgreementValidator(
        rules=[TieredSchemaAgreementCodePrefixRule(prefix="OPS"), TieredSchemaAgreementTitleLengthRule(max_length=120), TieredSchemaAgreementAllowedTitleRule(allowed=["global", "pending", "default"]), TieredSchemaAgreementRequiredCodeRule(message="tiered schema agreement needs this field"), TieredSchemaAgreementAccuracyRangeRule(min=3.8, max=1197.0)],
    )


class TieredSchemaAgreementStore(Protocol):
    """Keeps tiered schema agreements by code."""

    def find(self, code: str) -> TieredSchemaAgreement | None: ...

    def save(self, item: TieredSchemaAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSchemaAgreement]: ...


@dataclass
class MemoryTieredSchemaAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSchemaAgreement]
    order: list[str]

    def find(self, code: str) -> TieredSchemaAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSchemaAgreement) -> None:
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

    def list(self) -> list[TieredSchemaAgreement]:
        out: list[TieredSchemaAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schema_agreement_store() -> TieredSchemaAgreementStore:
    return MemoryTieredSchemaAgreementStore(items={}, order=[])


@dataclass
class CachedTieredSchemaAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSchemaAgreementStore
    entries: dict[str, TieredSchemaAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSchemaAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSchemaAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSchemaAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSchemaAgreement]:
        return self.inner.list()


def new_cached_tiered_schema_agreement_store(
    inner: MemoryTieredSchemaAgreementStore,
    ttl: int,
    clock: Clock,
) -> TieredSchemaAgreementStore:
    return CachedTieredSchemaAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSchemaAgreementQuery:
    """Selects tiered schema agreements. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSchemaAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSchemaAgreement]) -> list[TieredSchemaAgreement]:
        matched: list[TieredSchemaAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schema_agreements(
    store: TieredSchemaAgreementStore,
    query: TieredSchemaAgreementQuery,
) -> list[TieredSchemaAgreement]:
    return query.apply(store.list())


@dataclass
class TieredSchemaAgreementCoordinator:
    """Moves tiered schema agreements through their life cycle and keeps a journal of what it did."""

    store: TieredSchemaAgreementStore
    validator: TieredSchemaAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredSchemaAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredSchemaAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_schema_agreement_coordinator(
    store: TieredSchemaAgreementStore,
    clock: Clock,
) -> TieredSchemaAgreementCoordinator:
    return TieredSchemaAgreementCoordinator(
        store=store,
        validator=default_tiered_schema_agreement_validator(),
        clock=clock,
        journal=[],
    )


def normalize_tiered_schema_agreement_code(code: str) -> str:
    """Puts a tiered schema agreement code in its canonical TSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSA-"):
        return clean
    return f"TSA-{clean.replace(' ', '-')}"


def classify_tiered_schema_agreement(score: float) -> str:
    """Names the band a tiered schema agreement score falls in."""
    if score < 20.1:
        return "watch"
    if score < 36.0:
        return "low"
    return "minimal"
