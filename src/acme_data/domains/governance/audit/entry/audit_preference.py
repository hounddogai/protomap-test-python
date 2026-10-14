"""Audit preferences: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AuditPreferenceStatus(StrEnum):
    """Where a audit preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AuditPreference:
    """A audit preference as the audit team keeps it."""

    code: str
    title: str
    accuracy: float
    quantity: int
    watermark: int
    status: AuditPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AuditPreferenceStatus) -> bool:
        match self.status:
            case AuditPreferenceStatus.PROPOSED:
                match next_:
                    case AuditPreferenceStatus.APPROVED:
                        return True
                return False
            case AuditPreferenceStatus.APPROVED:
                match next_:
                    case AuditPreferenceStatus.REJECTED | AuditPreferenceStatus.WITHDRAWN:
                        return True
                return False
            case AuditPreferenceStatus.REJECTED:
                return next_ == AuditPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: AuditPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(float(self.watermark) * float(self.quantity), 2)

    def copy(self) -> AuditPreference:
        return AuditPreference(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            quantity=self.quantity,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_audit_preference(code: str, title: str) -> AuditPreference:
    """Starts a audit preference in status proposed."""
    return AuditPreference(
        code=code,
        title=title,
        accuracy=0.0,
        quantity=0,
        watermark=0,
        status=AuditPreferenceStatus.PROPOSED,
    )


class AuditPreferenceRule(Protocol):
    """A rule a audit preference must pass. Check returns its problems, or none."""

    def check(self, item: AuditPreference) -> list[str]: ...


@dataclass
class AuditPreferenceRequiredCodeRule:
    message: str

    def check(self, item: AuditPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditPreferenceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AuditPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class AuditPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: AuditPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: AuditPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditPreferenceValidator:
    """Runs every rule of a audit preference."""

    rules: list[AuditPreferenceRule]

    def validate(self, item: AuditPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_preference_validator() -> AuditPreferenceValidator:
    return AuditPreferenceValidator(
        rules=[AuditPreferenceRequiredCodeRule(message="audit preference needs a value"), AuditPreferenceAllowedTitleRule(allowed=["lenient", "capped"]), AuditPreferenceCodeLengthRule(max_length=80), AuditPreferenceCodePrefixRule(prefix="X")],
    )


class AuditPreferenceStore(Protocol):
    """Keeps audit preferences by code."""

    def find(self, code: str) -> AuditPreference | None: ...

    def save(self, item: AuditPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditPreference]: ...


@dataclass
class MemoryAuditPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditPreference]
    order: list[str]

    def find(self, code: str) -> AuditPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditPreference) -> None:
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

    def list(self) -> list[AuditPreference]:
        out: list[AuditPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_preference_store() -> AuditPreferenceStore:
    return MemoryAuditPreferenceStore(items={}, order=[])


@dataclass
class CachedAuditPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditPreferenceStore
    entries: dict[str, AuditPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditPreference]:
        return self.inner.list()


def new_cached_audit_preference_store(
    inner: MemoryAuditPreferenceStore,
    ttl: int,
    clock: Clock,
) -> AuditPreferenceStore:
    return CachedAuditPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditPreferenceQuery:
    """Selects audit preferences. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditPreference]) -> list[AuditPreference]:
        matched: list[AuditPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_preferences(store: AuditPreferenceStore, query: AuditPreferenceQuery) -> list[AuditPreference]:
    return query.apply(store.list())


@dataclass
class AuditPreferenceCoordinator:
    """Moves audit preferences through their life cycle and keeps a journal of what it did."""

    store: AuditPreferenceStore
    validator: AuditPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditPreferenceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditPreferenceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_audit_preference_coordinator(store: AuditPreferenceStore, clock: Clock) -> AuditPreferenceCoordinator:
    return AuditPreferenceCoordinator(
        store=store,
        validator=default_audit_preference_validator(),
        clock=clock,
        journal=[],
    )


def audit_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def audit_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_audit_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
