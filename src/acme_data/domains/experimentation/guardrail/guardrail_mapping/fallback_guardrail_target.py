"""Fallback guardrail targets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackGuardrailTargetStatus(StrEnum):
    """Where a fallback guardrail target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackGuardrailTarget:
    """A fallback guardrail target. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    notes: str
    created_at: int
    status: FallbackGuardrailTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGuardrailTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackGuardrailTargetStatus) -> bool:
        match self.status:
            case FallbackGuardrailTargetStatus.DRAFT:
                return next_ == FallbackGuardrailTargetStatus.SUSPENDED
            case FallbackGuardrailTargetStatus.PENDING:
                match next_:
                    case FallbackGuardrailTargetStatus.ACTIVE | FallbackGuardrailTargetStatus.CLOSED:
                        return True
                return False
            case FallbackGuardrailTargetStatus.ACTIVE:
                return next_ == FallbackGuardrailTargetStatus.SUSPENDED or next_ == FallbackGuardrailTargetStatus.CLOSED
            case FallbackGuardrailTargetStatus.SUSPENDED:
                return next_ == FallbackGuardrailTargetStatus.CLOSED
        return False

    def move_to(self, next_: FallbackGuardrailTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback guardrail target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> FallbackGuardrailTarget:
        return FallbackGuardrailTarget(
            code=self.code,
            title=self.title,
            currency=self.currency,
            notes=self.notes,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_guardrail_target(code: str, title: str) -> FallbackGuardrailTarget:
    """Starts a fallback guardrail target in status draft."""
    return FallbackGuardrailTarget(
        code=code,
        title=title,
        currency="",
        notes="",
        created_at=0,
        status=FallbackGuardrailTargetStatus.DRAFT,
    )


class FallbackGuardrailTargetRule(Protocol):
    """A rule a fallback guardrail target must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGuardrailTarget) -> list[str]: ...


@dataclass
class FallbackGuardrailTargetRequiredTitleRule:
    message: str

    def check(self, item: FallbackGuardrailTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailTargetRequiredCodeRule:
    message: str

    def check(self, item: FallbackGuardrailTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailTargetRequiredNotesRule:
    message: str

    def check(self, item: FallbackGuardrailTarget) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailTargetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackGuardrailTarget) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGuardrailTargetValidator:
    """Runs every rule of a fallback guardrail target."""

    rules: list[FallbackGuardrailTargetRule]

    def validate(self, item: FallbackGuardrailTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackGuardrailTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGuardrailTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_guardrail_target_validator() -> FallbackGuardrailTargetValidator:
    return FallbackGuardrailTargetValidator(
        rules=[FallbackGuardrailTargetRequiredTitleRule(message="fallback guardrail target needs a value"), FallbackGuardrailTargetRequiredCodeRule(message="fallback guardrail target needs a value"), FallbackGuardrailTargetRequiredNotesRule(message="fallback guardrail target needs a value"), FallbackGuardrailTargetCreatedAtRangeRule(min=1000, max=3600)],
    )


class FallbackGuardrailTargetStore(Protocol):
    """Keeps fallback guardrail targets by code."""

    def find(self, code: str) -> FallbackGuardrailTarget | None: ...

    def save(self, item: FallbackGuardrailTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGuardrailTarget]: ...


@dataclass
class MemoryFallbackGuardrailTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGuardrailTarget]
    order: list[str]

    def find(self, code: str) -> FallbackGuardrailTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGuardrailTarget) -> None:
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

    def list(self) -> list[FallbackGuardrailTarget]:
        out: list[FallbackGuardrailTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_guardrail_target_store() -> FallbackGuardrailTargetStore:
    return MemoryFallbackGuardrailTargetStore(items={}, order=[])


@dataclass
class CachedFallbackGuardrailTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGuardrailTargetStore
    entries: dict[str, FallbackGuardrailTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGuardrailTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGuardrailTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGuardrailTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGuardrailTarget]:
        return self.inner.list()


def new_cached_fallback_guardrail_target_store(
    inner: MemoryFallbackGuardrailTargetStore,
    ttl: int,
    clock: Clock,
) -> FallbackGuardrailTargetStore:
    return CachedFallbackGuardrailTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGuardrailTargetQuery:
    """Selects fallback guardrail targets. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGuardrailTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGuardrailTarget]) -> list[FallbackGuardrailTarget]:
        matched: list[FallbackGuardrailTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_guardrail_targets(
    store: FallbackGuardrailTargetStore,
    query: FallbackGuardrailTargetQuery,
) -> list[FallbackGuardrailTarget]:
    return query.apply(store.list())


@dataclass
class FallbackGuardrailTargetService:
    """Moves fallback guardrail targets through their life cycle and keeps a journal of what it did."""

    store: FallbackGuardrailTargetStore
    validator: FallbackGuardrailTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail target {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackGuardrailTargetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackGuardrailTargetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_guardrail_target_service(
    store: FallbackGuardrailTargetStore,
    clock: Clock,
) -> FallbackGuardrailTargetService:
    return FallbackGuardrailTargetService(
        store=store,
        validator=default_fallback_guardrail_target_validator(),
        clock=clock,
        journal=[],
    )


def fallback_guardrail_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_fallback_guardrail_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-guardrail-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
