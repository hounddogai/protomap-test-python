"""Domain overrides: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DomainOverrideStatus(StrEnum):
    """Where a domain override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainOverride:
    """A domain override as the domain team keeps it."""

    code: str
    name: str
    duration_minutes: int
    channel: str
    updated_at: int
    column: str
    attempts: int
    active: bool
    timezone: str
    status: DomainOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainOverrideStatus) -> bool:
        match self.status:
            case DomainOverrideStatus.OPEN:
                match next_:
                    case DomainOverrideStatus.IN_REVIEW:
                        return True
                return False
            case DomainOverrideStatus.IN_REVIEW:
                return next_ == DomainOverrideStatus.REOPENED
            case DomainOverrideStatus.RESOLVED:
                match next_:
                    case DomainOverrideStatus.ARCHIVED:
                        return True
                return False
            case DomainOverrideStatus.REOPENED:
                return next_ == DomainOverrideStatus.ARCHIVED
        return False

    def move_to(self, next_: DomainOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) * float(self.duration_minutes), 2)

    def copy(self) -> DomainOverride:
        return DomainOverride(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            channel=self.channel,
            updated_at=self.updated_at,
            column=self.column,
            attempts=self.attempts,
            active=self.active,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_domain_override(code: str, name: str) -> DomainOverride:
    """Starts a domain override in status open."""
    return DomainOverride(
        code=code,
        name=name,
        duration_minutes=0,
        channel="",
        updated_at=0,
        column="",
        attempts=0,
        active=False,
        timezone="",
        status=DomainOverrideStatus.OPEN,
    )


class DomainOverrideRule(Protocol):
    """A rule a domain override must pass. Check returns its problems, or none."""

    def check(self, item: DomainOverride) -> list[str]: ...


@dataclass
class DomainOverrideRequiredChannelRule:
    message: str

    def check(self, item: DomainOverride) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainOverrideCodeLengthRule:
    max_length: int

    def check(self, item: DomainOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainOverrideRequiredColumnRule:
    message: str

    def check(self, item: DomainOverride) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainOverrideNameLengthRule:
    max_length: int

    def check(self, item: DomainOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainOverrideActiveGuardRule:
    limit: int

    def check(self, item: DomainOverride) -> list[str]:
        if item.active and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while active"]
        return []


@dataclass
class DomainOverrideValidator:
    """Runs every rule of a domain override."""

    rules: list[DomainOverrideRule]

    def validate(self, item: DomainOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_override_validator() -> DomainOverrideValidator:
    return DomainOverrideValidator(
        rules=[DomainOverrideRequiredChannelRule(message="domain override needs this field"), DomainOverrideCodeLengthRule(max_length=3600), DomainOverrideRequiredColumnRule(message="domain override needs an entry"), DomainOverrideNameLengthRule(max_length=86400), DomainOverrideActiveGuardRule(limit=86400)],
    )


class DomainOverrideStore(Protocol):
    """Keeps domain overrides by code."""

    def find(self, code: str) -> DomainOverride | None: ...

    def save(self, item: DomainOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainOverride]: ...


@dataclass
class MemoryDomainOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainOverride]
    order: list[str]

    def find(self, code: str) -> DomainOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainOverride) -> None:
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

    def list(self) -> list[DomainOverride]:
        out: list[DomainOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_override_store() -> DomainOverrideStore:
    return MemoryDomainOverrideStore(items={}, order=[])


@dataclass
class CachedDomainOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainOverrideStore
    entries: dict[str, DomainOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainOverride]:
        return self.inner.list()


def new_cached_domain_override_store(
    inner: MemoryDomainOverrideStore,
    ttl: int,
    clock: Clock,
) -> DomainOverrideStore:
    return CachedDomainOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainOverrideQuery:
    """Selects domain overrides. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainOverride]) -> list[DomainOverride]:
        matched: list[DomainOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_overrides(store: DomainOverrideStore, query: DomainOverrideQuery) -> list[DomainOverride]:
    return query.apply(store.list())


@dataclass
class DomainOverrideView:
    """How screens and exports show a domain override."""

    code: str
    name: str
    duration_minutes: str
    channel: str
    updated_at_text: str
    column: str
    attempts: str
    active_text: str
    timezone: str
    status_label: str


def to_domain_override_view(item: DomainOverride) -> DomainOverrideView:
    return DomainOverrideView(
        code=truncate(item.code, 120),
        name=item.name,
        duration_minutes=str(item.duration_minutes),
        channel=item.channel,
        updated_at_text=str(item.updated_at),
        column=item.column,
        attempts=str(item.attempts),
        active_text=f"{item.active}",
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_domain_override_views(items: list[DomainOverride]) -> list[DomainOverrideView]:
    views: list[DomainOverrideView] = []
    for item in items:
        views.append(to_domain_override_view(item))
    return views


def sum_domain_override_view(view: DomainOverrideView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_updated_at = int(view.updated_at_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_duration_minutes) + float(parsed_updated_at) + float(parsed_attempts)


@dataclass
class DomainOverrideWorkflow:
    """Moves domain overrides through their life cycle and keeps a journal of what it did."""

    store: DomainOverrideStore
    validator: DomainOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain override {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_domain_override_workflow(store: DomainOverrideStore, clock: Clock) -> DomainOverrideWorkflow:
    return DomainOverrideWorkflow(
        store=store,
        validator=default_domain_override_validator(),
        clock=clock,
        journal=[],
    )


def normalize_domain_override_code(code: str) -> str:
    """Puts a domain override code in its canonical DO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DO-"):
        return clean
    return f"DO-{clean.replace(' ', '-')}"


def classify_domain_override(score: float) -> str:
    """Names the band a domain override score falls in."""
    if score < 23.7:
        return "medium"
    if score < 52.1:
        return "elevated"
    return "watch"


def domain_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
