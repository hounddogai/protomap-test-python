"""Seasonal cache entry exceptions: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalCacheEntryExceptionStatus(StrEnum):
    """Where a seasonal cache entry exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalCacheEntryException:
    """The record of a seasonal cache entry exception and its current status."""

    code: str
    label: str
    duration_minutes: int
    category: str
    starts_at: int
    priority: int
    revision: int
    status: SeasonalCacheEntryExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCacheEntryExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCacheEntryExceptionStatus) -> bool:
        match self.status:
            case SeasonalCacheEntryExceptionStatus.OPEN:
                return next_ == SeasonalCacheEntryExceptionStatus.RESOLVED
            case SeasonalCacheEntryExceptionStatus.IN_REVIEW:
                match next_:
                    case SeasonalCacheEntryExceptionStatus.REOPENED:
                        return True
                return False
            case SeasonalCacheEntryExceptionStatus.RESOLVED:
                match next_:
                    case SeasonalCacheEntryExceptionStatus.ARCHIVED:
                        return True
                return False
            case SeasonalCacheEntryExceptionStatus.REOPENED:
                match next_:
                    case SeasonalCacheEntryExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCacheEntryExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cache entry exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - float(self.priority), 2)

    def copy(self) -> SeasonalCacheEntryException:
        return SeasonalCacheEntryException(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            category=self.category,
            starts_at=self.starts_at,
            priority=self.priority,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_cache_entry_exception(code: str, label: str) -> SeasonalCacheEntryException:
    """Starts a seasonal cache entry exception in status open."""
    return SeasonalCacheEntryException(
        code=code,
        label=label,
        duration_minutes=0,
        category="",
        starts_at=0,
        priority=0,
        revision=0,
        status=SeasonalCacheEntryExceptionStatus.OPEN,
    )


class SeasonalCacheEntryExceptionRule(Protocol):
    """A rule a seasonal cache entry exception must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCacheEntryException) -> list[str]: ...


@dataclass
class SeasonalCacheEntryExceptionCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalCacheEntryException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCacheEntryExceptionAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalCacheEntryException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class SeasonalCacheEntryExceptionRequiredCodeRule:
    message: str

    def check(self, item: SeasonalCacheEntryException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryExceptionValidator:
    """Runs every rule of a seasonal cache entry exception."""

    rules: list[SeasonalCacheEntryExceptionRule]

    def validate(self, item: SeasonalCacheEntryException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalCacheEntryException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCacheEntryException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cache_entry_exception_validator() -> SeasonalCacheEntryExceptionValidator:
    return SeasonalCacheEntryExceptionValidator(
        rules=[SeasonalCacheEntryExceptionCodeLengthRule(max_length=120), SeasonalCacheEntryExceptionAllowedCodeRule(allowed=[]), SeasonalCacheEntryExceptionRequiredCodeRule(message="seasonal cache entry exception needs this field")],
    )


class SeasonalCacheEntryExceptionStore(Protocol):
    """Keeps seasonal cache entry exceptions by code."""

    def find(self, code: str) -> SeasonalCacheEntryException | None: ...

    def save(self, item: SeasonalCacheEntryException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCacheEntryException]: ...


@dataclass
class MemorySeasonalCacheEntryExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCacheEntryException]
    order: list[str]

    def find(self, code: str) -> SeasonalCacheEntryException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCacheEntryException) -> None:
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

    def list(self) -> list[SeasonalCacheEntryException]:
        out: list[SeasonalCacheEntryException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cache_entry_exception_store() -> SeasonalCacheEntryExceptionStore:
    return MemorySeasonalCacheEntryExceptionStore(items={}, order=[])


@dataclass
class CachedSeasonalCacheEntryExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCacheEntryExceptionStore
    entries: dict[str, SeasonalCacheEntryException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCacheEntryException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCacheEntryException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCacheEntryException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCacheEntryException]:
        return self.inner.list()


def new_cached_seasonal_cache_entry_exception_store(
    inner: MemorySeasonalCacheEntryExceptionStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCacheEntryExceptionStore:
    return CachedSeasonalCacheEntryExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCacheEntryExceptionQuery:
    """Selects seasonal cache entry exceptions. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCacheEntryException) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCacheEntryException]) -> list[SeasonalCacheEntryException]:
        matched: list[SeasonalCacheEntryException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cache_entry_exceptions(
    store: SeasonalCacheEntryExceptionStore,
    query: SeasonalCacheEntryExceptionQuery,
) -> list[SeasonalCacheEntryException]:
    return query.apply(store.list())


@dataclass
class SeasonalCacheEntryExceptionManager:
    """Moves seasonal cache entry exceptions through their life cycle and keeps a journal of what it did."""

    store: SeasonalCacheEntryExceptionStore
    validator: SeasonalCacheEntryExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cache entry exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalCacheEntryExceptionStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cache entry exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalCacheEntryExceptionStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_cache_entry_exception_manager(
    store: SeasonalCacheEntryExceptionStore,
    clock: Clock,
) -> SeasonalCacheEntryExceptionManager:
    return SeasonalCacheEntryExceptionManager(
        store=store,
        validator=default_seasonal_cache_entry_exception_validator(),
        clock=clock,
        journal=[],
    )


def merge_seasonal_cache_entry_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_cache_entry_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_cache_entry_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-cache-entry-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
