"""Purpose agreements: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class PurposeAgreementStatus(StrEnum):
    """Where a purpose agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PurposeAgreement:
    """One purpose agreement, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    created_at: int
    phone: str
    status: PurposeAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeAgreementStatus) -> bool:
        match self.status:
            case PurposeAgreementStatus.REQUESTED:
                return next_ == PurposeAgreementStatus.REVOKED
            case PurposeAgreementStatus.GRANTED:
                return next_ == PurposeAgreementStatus.REVOKED
            case PurposeAgreementStatus.REVOKED:
                match next_:
                    case PurposeAgreementStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.quantity) - float(self.created_at), 2)

    def copy(self) -> PurposeAgreement:
        return PurposeAgreement(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            created_at=self.created_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_agreement(code: str, title: str) -> PurposeAgreement:
    """Starts a purpose agreement in status requested."""
    return PurposeAgreement(
        code=code,
        title=title,
        quantity=0,
        created_at=0,
        phone="",
        status=PurposeAgreementStatus.REQUESTED,
    )


class PurposeAgreementRule(Protocol):
    """A rule a purpose agreement must pass. Check returns its problems, or none."""

    def check(self, item: PurposeAgreement) -> list[str]: ...


@dataclass
class PurposeAgreementCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PurposeAgreement) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PurposeAgreementPhoneLengthRule:
    max_length: int

    def check(self, item: PurposeAgreement) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAgreementCodeLengthRule:
    max_length: int

    def check(self, item: PurposeAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAgreementRequiredCodeRule:
    message: str

    def check(self, item: PurposeAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAgreementRequiredPhoneRule:
    message: str

    def check(self, item: PurposeAgreement) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAgreementRequiredTitleRule:
    message: str

    def check(self, item: PurposeAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAgreementValidator:
    """Runs every rule of a purpose agreement."""

    rules: list[PurposeAgreementRule]

    def validate(self, item: PurposeAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_agreement_validator() -> PurposeAgreementValidator:
    return PurposeAgreementValidator(
        rules=[PurposeAgreementCreatedAtRangeRule(min=64, max=3600), PurposeAgreementPhoneLengthRule(max_length=32), PurposeAgreementCodeLengthRule(max_length=1000), PurposeAgreementRequiredCodeRule(message="purpose agreement needs a value"), PurposeAgreementRequiredPhoneRule(message="purpose agreement needs this field"), PurposeAgreementRequiredTitleRule(message="purpose agreement needs a value")],
    )


class PurposeAgreementStore(Protocol):
    """Keeps purpose agreements by code."""

    def find(self, code: str) -> PurposeAgreement | None: ...

    def save(self, item: PurposeAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeAgreement]: ...


@dataclass
class MemoryPurposeAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeAgreement]
    order: list[str]

    def find(self, code: str) -> PurposeAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeAgreement) -> None:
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

    def list(self) -> list[PurposeAgreement]:
        out: list[PurposeAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_agreement_store() -> PurposeAgreementStore:
    return MemoryPurposeAgreementStore(items={}, order=[])


@dataclass
class CachedPurposeAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeAgreementStore
    entries: dict[str, PurposeAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeAgreement]:
        return self.inner.list()


def new_cached_purpose_agreement_store(
    inner: MemoryPurposeAgreementStore,
    ttl: int,
    clock: Clock,
) -> PurposeAgreementStore:
    return CachedPurposeAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeAgreementQuery:
    """Selects purpose agreements. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeAgreement]) -> list[PurposeAgreement]:
        matched: list[PurposeAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_agreements(store: PurposeAgreementStore, query: PurposeAgreementQuery) -> list[PurposeAgreement]:
    return query.apply(store.list())


@dataclass
class PurposeAgreementManager:
    """Moves purpose agreements through their life cycle and keeps a journal of what it did."""

    store: PurposeAgreementStore
    validator: PurposeAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeAgreementStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeAgreementStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_purpose_agreement_manager(store: PurposeAgreementStore, clock: Clock) -> PurposeAgreementManager:
    return PurposeAgreementManager(
        store=store,
        validator=default_purpose_agreement_validator(),
        clock=clock,
        journal=[],
    )


def purpose_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_purpose_agreement(score: float) -> str:
    """Names the band a purpose agreement score falls in."""
    if score < 13.3:
        return "watch"
    if score < 57.1:
        return "low"
    return "elevated"
