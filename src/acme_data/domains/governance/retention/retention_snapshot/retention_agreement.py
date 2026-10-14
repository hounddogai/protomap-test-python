"""Retention agreements: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionAgreementStatus(StrEnum):
    """Where a retention agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RetentionAgreement:
    """One retention agreement, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    schema_version: int
    amount: float
    discount: float
    description: str
    status: RetentionAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionAgreementStatus) -> bool:
        match self.status:
            case RetentionAgreementStatus.REQUESTED:
                match next_:
                    case RetentionAgreementStatus.GRANTED:
                        return True
                return False
            case RetentionAgreementStatus.GRANTED:
                match next_:
                    case RetentionAgreementStatus.EXPIRED:
                        return True
                return False
            case RetentionAgreementStatus.REVOKED:
                match next_:
                    case RetentionAgreementStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.discount * float(self.created_at), 2)

    def copy(self) -> RetentionAgreement:
        return RetentionAgreement(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            schema_version=self.schema_version,
            amount=self.amount,
            discount=self.discount,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_retention_agreement(code: str, label: str) -> RetentionAgreement:
    """Starts a retention agreement in status requested."""
    return RetentionAgreement(
        code=code,
        label=label,
        created_at=0,
        schema_version=0,
        amount=0.0,
        discount=0.0,
        description="",
        status=RetentionAgreementStatus.REQUESTED,
    )


class RetentionAgreementRule(Protocol):
    """A rule a retention agreement must pass. Check returns its problems, or none."""

    def check(self, item: RetentionAgreement) -> list[str]: ...


@dataclass
class RetentionAgreementCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionAgreement) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionAgreementSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RetentionAgreement) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class RetentionAgreementCodePrefixRule:
    prefix: str

    def check(self, item: RetentionAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionAgreementLabelLengthRule:
    max_length: int

    def check(self, item: RetentionAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionAgreementDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RetentionAgreement) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionAgreementValidator:
    """Runs every rule of a retention agreement."""

    rules: list[RetentionAgreementRule]

    def validate(self, item: RetentionAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_agreement_validator() -> RetentionAgreementValidator:
    return RetentionAgreementValidator(
        rules=[RetentionAgreementCreatedAtRangeRule(min=32, max=3600), RetentionAgreementSchemaVersionRangeRule(min=1000, max=86400), RetentionAgreementCodePrefixRule(prefix="OPS"), RetentionAgreementLabelLengthRule(max_length=3600), RetentionAgreementDiscountRangeRule(min=9.1, max=4168.6)],
    )


class RetentionAgreementStore(Protocol):
    """Keeps retention agreements by code."""

    def find(self, code: str) -> RetentionAgreement | None: ...

    def save(self, item: RetentionAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionAgreement]: ...


@dataclass
class MemoryRetentionAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionAgreement]
    order: list[str]

    def find(self, code: str) -> RetentionAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionAgreement) -> None:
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

    def list(self) -> list[RetentionAgreement]:
        out: list[RetentionAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_agreement_store() -> RetentionAgreementStore:
    return MemoryRetentionAgreementStore(items={}, order=[])


@dataclass
class CachedRetentionAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionAgreementStore
    entries: dict[str, RetentionAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionAgreement]:
        return self.inner.list()


def new_cached_retention_agreement_store(
    inner: MemoryRetentionAgreementStore,
    ttl: int,
    clock: Clock,
) -> RetentionAgreementStore:
    return CachedRetentionAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RetentionAgreementQuery:
    """Selects retention agreements. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionAgreement]) -> list[RetentionAgreement]:
        matched: list[RetentionAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_agreements(
    store: RetentionAgreementStore,
    query: RetentionAgreementQuery,
) -> list[RetentionAgreement]:
    return query.apply(store.list())


@dataclass
class RetentionAgreementService:
    """Moves retention agreements through their life cycle and keeps a journal of what it did."""

    store: RetentionAgreementStore
    validator: RetentionAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionAgreementStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionAgreementStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_retention_agreement_service(store: RetentionAgreementStore, clock: Clock) -> RetentionAgreementService:
    return RetentionAgreementService(
        store=store,
        validator=default_retention_agreement_validator(),
        clock=clock,
        journal=[],
    )


def retention_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_retention_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def retention_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16509.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16509.0:
            break
        spent += amount
        accepted += 1
    return accepted
