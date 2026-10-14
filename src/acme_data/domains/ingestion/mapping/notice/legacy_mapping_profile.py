"""Legacy mapping profiles: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class LegacyMappingProfileStatus(StrEnum):
    """Where a legacy mapping profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyMappingProfile:
    """The record of a legacy mapping profile and its current status."""

    code: str
    title: str
    column: str
    limit: int
    cost: float
    created_at: int
    null_ratio: float
    model_id: str
    status: LegacyMappingProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMappingProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyMappingProfileStatus) -> bool:
        match self.status:
            case LegacyMappingProfileStatus.DRAFT:
                match next_:
                    case LegacyMappingProfileStatus.ACTIVE | LegacyMappingProfileStatus.CLOSED:
                        return True
                return False
            case LegacyMappingProfileStatus.PENDING:
                return next_ == LegacyMappingProfileStatus.SUSPENDED
            case LegacyMappingProfileStatus.ACTIVE:
                match next_:
                    case LegacyMappingProfileStatus.CLOSED:
                        return True
                return False
            case LegacyMappingProfileStatus.SUSPENDED:
                match next_:
                    case LegacyMappingProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMappingProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy mapping profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.created_at) - float(self.limit), 2)

    def copy(self) -> LegacyMappingProfile:
        return LegacyMappingProfile(
            code=self.code,
            title=self.title,
            column=self.column,
            limit=self.limit,
            cost=self.cost,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_mapping_profile(code: str, title: str) -> LegacyMappingProfile:
    """Starts a legacy mapping profile in status draft."""
    return LegacyMappingProfile(
        code=code,
        title=title,
        column="",
        limit=0,
        cost=0.0,
        created_at=0,
        null_ratio=0.0,
        model_id="",
        status=LegacyMappingProfileStatus.DRAFT,
    )


class LegacyMappingProfileRule(Protocol):
    """A rule a legacy mapping profile must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMappingProfile) -> list[str]: ...


@dataclass
class LegacyMappingProfileRequiredCodeRule:
    message: str

    def check(self, item: LegacyMappingProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMappingProfileColumnLengthRule:
    max_length: int

    def check(self, item: LegacyMappingProfile) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMappingProfileLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMappingProfile) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class LegacyMappingProfileModelIdLengthRule:
    max_length: int

    def check(self, item: LegacyMappingProfile) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMappingProfileValidator:
    """Runs every rule of a legacy mapping profile."""

    rules: list[LegacyMappingProfileRule]

    def validate(self, item: LegacyMappingProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyMappingProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMappingProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_mapping_profile_validator() -> LegacyMappingProfileValidator:
    return LegacyMappingProfileValidator(
        rules=[LegacyMappingProfileRequiredCodeRule(message="legacy mapping profile needs an entry"), LegacyMappingProfileColumnLengthRule(max_length=64), LegacyMappingProfileLimitRangeRule(min=255, max=3600), LegacyMappingProfileModelIdLengthRule(max_length=120)],
    )


class LegacyMappingProfileStore(Protocol):
    """Keeps legacy mapping profiles by code."""

    def find(self, code: str) -> LegacyMappingProfile | None: ...

    def save(self, item: LegacyMappingProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMappingProfile]: ...


@dataclass
class MemoryLegacyMappingProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMappingProfile]
    order: list[str]

    def find(self, code: str) -> LegacyMappingProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMappingProfile) -> None:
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

    def list(self) -> list[LegacyMappingProfile]:
        out: list[LegacyMappingProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_mapping_profile_store() -> LegacyMappingProfileStore:
    return MemoryLegacyMappingProfileStore(items={}, order=[])


@dataclass
class CachedLegacyMappingProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMappingProfileStore
    entries: dict[str, LegacyMappingProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMappingProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMappingProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMappingProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMappingProfile]:
        return self.inner.list()


def new_cached_legacy_mapping_profile_store(
    inner: MemoryLegacyMappingProfileStore,
    ttl: int,
    clock: Clock,
) -> LegacyMappingProfileStore:
    return CachedLegacyMappingProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMappingProfileQuery:
    """Selects legacy mapping profiles. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMappingProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMappingProfile]) -> list[LegacyMappingProfile]:
        matched: list[LegacyMappingProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_mapping_profiles(
    store: LegacyMappingProfileStore,
    query: LegacyMappingProfileQuery,
) -> list[LegacyMappingProfile]:
    return query.apply(store.list())


@dataclass
class LegacyMappingProfileWorkflow:
    """Moves legacy mapping profiles through their life cycle and keeps a journal of what it did."""

    store: LegacyMappingProfileStore
    validator: LegacyMappingProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy mapping profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMappingProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy mapping profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMappingProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_mapping_profile_workflow(
    store: LegacyMappingProfileStore,
    clock: Clock,
) -> LegacyMappingProfileWorkflow:
    return LegacyMappingProfileWorkflow(
        store=store,
        validator=default_legacy_mapping_profile_validator(),
        clock=clock,
        journal=[],
    )


def legacy_mapping_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def legacy_mapping_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37382.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37382.0:
            break
        spent += amount
        accepted += 1
    return accepted
