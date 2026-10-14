"""Fallback incident preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackIncidentPreferenceStatus(StrEnum):
    """Where a fallback incident preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackIncidentPreference:
    """The record of a fallback incident preference and its current status."""

    code: str
    name: str
    threshold: float
    description: str
    score: float
    attributes: dict[str, str]
    unit: str
    priority: int
    expires_at: int
    status: FallbackIncidentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackIncidentPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackIncidentPreferenceStatus) -> bool:
        match self.status:
            case FallbackIncidentPreferenceStatus.DRAFT:
                return next_ == FallbackIncidentPreferenceStatus.PENDING
            case FallbackIncidentPreferenceStatus.PENDING:
                return next_ == FallbackIncidentPreferenceStatus.ACTIVE
            case FallbackIncidentPreferenceStatus.ACTIVE:
                return next_ == FallbackIncidentPreferenceStatus.SUSPENDED
            case FallbackIncidentPreferenceStatus.SUSPENDED:
                return next_ == FallbackIncidentPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: FallbackIncidentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback incident preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(float(self.expires_at) * float(self.priority), 2)

    def copy(self) -> FallbackIncidentPreference:
        return FallbackIncidentPreference(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            description=self.description,
            score=self.score,
            attributes=self.attributes,
            unit=self.unit,
            priority=self.priority,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_incident_preference(code: str, name: str) -> FallbackIncidentPreference:
    """Starts a fallback incident preference in status draft."""
    return FallbackIncidentPreference(
        code=code,
        name=name,
        threshold=0.0,
        description="",
        score=0.0,
        attributes={},
        unit="",
        priority=0,
        expires_at=0,
        status=FallbackIncidentPreferenceStatus.DRAFT,
    )


class FallbackIncidentPreferenceRule(Protocol):
    """A rule a fallback incident preference must pass. Check returns its problems, or none."""

    def check(self, item: FallbackIncidentPreference) -> list[str]: ...


@dataclass
class FallbackIncidentPreferenceDescriptionLengthRule:
    max_length: int

    def check(self, item: FallbackIncidentPreference) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIncidentPreferenceNameLengthRule:
    max_length: int

    def check(self, item: FallbackIncidentPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIncidentPreferencePriorityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackIncidentPreference) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class FallbackIncidentPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: FallbackIncidentPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIncidentPreferenceRequiredUnitRule:
    message: str

    def check(self, item: FallbackIncidentPreference) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackIncidentPreferenceValidator:
    """Runs every rule of a fallback incident preference."""

    rules: list[FallbackIncidentPreferenceRule]

    def validate(self, item: FallbackIncidentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackIncidentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackIncidentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_incident_preference_validator() -> FallbackIncidentPreferenceValidator:
    return FallbackIncidentPreferenceValidator(
        rules=[FallbackIncidentPreferenceDescriptionLengthRule(max_length=86400), FallbackIncidentPreferenceNameLengthRule(max_length=80), FallbackIncidentPreferencePriorityRangeRule(min=120, max=3600), FallbackIncidentPreferenceCodeLengthRule(max_length=3600), FallbackIncidentPreferenceRequiredUnitRule(message="fallback incident preference needs a value")],
    )


class FallbackIncidentPreferenceStore(Protocol):
    """Keeps fallback incident preferences by code."""

    def find(self, code: str) -> FallbackIncidentPreference | None: ...

    def save(self, item: FallbackIncidentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackIncidentPreference]: ...


@dataclass
class MemoryFallbackIncidentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackIncidentPreference]
    order: list[str]

    def find(self, code: str) -> FallbackIncidentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackIncidentPreference) -> None:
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

    def list(self) -> list[FallbackIncidentPreference]:
        out: list[FallbackIncidentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_incident_preference_store() -> FallbackIncidentPreferenceStore:
    return MemoryFallbackIncidentPreferenceStore(items={}, order=[])


@dataclass
class CachedFallbackIncidentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackIncidentPreferenceStore
    entries: dict[str, FallbackIncidentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackIncidentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackIncidentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackIncidentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackIncidentPreference]:
        return self.inner.list()


def new_cached_fallback_incident_preference_store(
    inner: MemoryFallbackIncidentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> FallbackIncidentPreferenceStore:
    return CachedFallbackIncidentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackIncidentPreferenceQuery:
    """Selects fallback incident preferences. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackIncidentPreference) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackIncidentPreference]) -> list[FallbackIncidentPreference]:
        matched: list[FallbackIncidentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_incident_preferences(
    store: FallbackIncidentPreferenceStore,
    query: FallbackIncidentPreferenceQuery,
) -> list[FallbackIncidentPreference]:
    return query.apply(store.list())


@dataclass
class FallbackIncidentPreferenceView:
    """How screens and exports show a fallback incident preference."""

    code: str
    name: str
    threshold: str
    description: str
    score: str
    unit: str
    priority: str
    expires_at_text: str
    status_label: str


def to_fallback_incident_preference_view(item: FallbackIncidentPreference) -> FallbackIncidentPreferenceView:
    return FallbackIncidentPreferenceView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        description=item.description,
        score=format(item.score, ".2f"),
        unit=item.unit,
        priority=str(item.priority),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_incident_preference_views(
    items: list[FallbackIncidentPreference],
) -> list[FallbackIncidentPreferenceView]:
    views: list[FallbackIncidentPreferenceView] = []
    for item in items:
        views.append(to_fallback_incident_preference_view(item))
    return views


def sum_fallback_incident_preference_view(view: FallbackIncidentPreferenceView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_score = float(view.score)
    parsed_priority = int(view.priority)
    return parsed_threshold + parsed_score + float(parsed_priority)


@dataclass
class FallbackIncidentPreferenceCoordinator:
    """Moves fallback incident preferences through their life cycle and keeps a journal of what it did."""

    store: FallbackIncidentPreferenceStore
    validator: FallbackIncidentPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback incident preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackIncidentPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback incident preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackIncidentPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_incident_preference_coordinator(
    store: FallbackIncidentPreferenceStore,
    clock: Clock,
) -> FallbackIncidentPreferenceCoordinator:
    return FallbackIncidentPreferenceCoordinator(
        store=store,
        validator=default_fallback_incident_preference_validator(),
        clock=clock,
        journal=[],
    )


def fallback_incident_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9408.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9408.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_incident_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-incident-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
