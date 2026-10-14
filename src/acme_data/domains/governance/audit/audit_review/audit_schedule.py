"""Audit schedules: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AuditScheduleStatus(StrEnum):
    """Where a audit schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AuditSchedule:
    """One audit schedule, with what the planners need to act on it."""

    code: str
    title: str
    updated_at: int
    batch_size: int
    category: str
    status: AuditScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AuditScheduleStatus) -> bool:
        match self.status:
            case AuditScheduleStatus.REQUESTED:
                return next_ == AuditScheduleStatus.REVOKED
            case AuditScheduleStatus.GRANTED:
                return next_ == AuditScheduleStatus.REVOKED
            case AuditScheduleStatus.REVOKED:
                return next_ == AuditScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: AuditScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) - float(self.updated_at), 2)

    def copy(self) -> AuditSchedule:
        return AuditSchedule(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            batch_size=self.batch_size,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_audit_schedule(code: str, title: str) -> AuditSchedule:
    """Starts a audit schedule in status requested."""
    return AuditSchedule(
        code=code,
        title=title,
        updated_at=0,
        batch_size=0,
        category="",
        status=AuditScheduleStatus.REQUESTED,
    )


class AuditScheduleRule(Protocol):
    """A rule a audit schedule must pass. Check returns its problems, or none."""

    def check(self, item: AuditSchedule) -> list[str]: ...


@dataclass
class AuditScheduleTitleLengthRule:
    max_length: int

    def check(self, item: AuditSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditScheduleCategoryLengthRule:
    max_length: int

    def check(self, item: AuditSchedule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditScheduleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AuditSchedule) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class AuditScheduleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AuditSchedule) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditScheduleRequiredCodeRule:
    message: str

    def check(self, item: AuditSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditScheduleValidator:
    """Runs every rule of a audit schedule."""

    rules: list[AuditScheduleRule]

    def validate(self, item: AuditSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_schedule_validator() -> AuditScheduleValidator:
    return AuditScheduleValidator(
        rules=[AuditScheduleTitleLengthRule(max_length=16), AuditScheduleCategoryLengthRule(max_length=120), AuditScheduleBatchSizeRangeRule(min=64, max=120), AuditScheduleUpdatedAtRangeRule(min=64, max=255), AuditScheduleRequiredCodeRule(message="audit schedule needs this field")],
    )


class AuditScheduleStore(Protocol):
    """Keeps audit schedules by code."""

    def find(self, code: str) -> AuditSchedule | None: ...

    def save(self, item: AuditSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditSchedule]: ...


@dataclass
class MemoryAuditScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditSchedule]
    order: list[str]

    def find(self, code: str) -> AuditSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditSchedule) -> None:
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

    def list(self) -> list[AuditSchedule]:
        out: list[AuditSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_schedule_store() -> AuditScheduleStore:
    return MemoryAuditScheduleStore(items={}, order=[])


@dataclass
class CachedAuditScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditScheduleStore
    entries: dict[str, AuditSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditSchedule]:
        return self.inner.list()


def new_cached_audit_schedule_store(inner: MemoryAuditScheduleStore, ttl: int, clock: Clock) -> AuditScheduleStore:
    return CachedAuditScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditScheduleQuery:
    """Selects audit schedules. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditSchedule]) -> list[AuditSchedule]:
        matched: list[AuditSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_schedules(store: AuditScheduleStore, query: AuditScheduleQuery) -> list[AuditSchedule]:
    return query.apply(store.list())


@dataclass
class AuditScheduleService:
    """Moves audit schedules through their life cycle and keeps a journal of what it did."""

    store: AuditScheduleStore
    validator: AuditScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_audit_schedule_service(store: AuditScheduleStore, clock: Clock) -> AuditScheduleService:
    return AuditScheduleService(store=store, validator=default_audit_schedule_validator(), clock=clock, journal=[])


def audit_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_audit_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_audit_schedule_code(code: str) -> str:
    """Puts a audit schedule code in its canonical AS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AS-"):
        return clean
    return f"AS-{clean.replace(' ', '-')}"
