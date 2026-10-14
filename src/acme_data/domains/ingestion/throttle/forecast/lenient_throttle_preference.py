"""Lenient throttle preferences: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientThrottlePreferenceStatus(StrEnum):
    """Where a lenient throttle preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientThrottlePreference:
    """The record of a lenient throttle preference and its current status."""

    code: str
    name: str
    starts_at: int
    source: str
    column: str
    status: LenientThrottlePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientThrottlePreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientThrottlePreferenceStatus) -> bool:
        match self.status:
            case LenientThrottlePreferenceStatus.PROPOSED:
                match next_:
                    case LenientThrottlePreferenceStatus.REJECTED | LenientThrottlePreferenceStatus.WITHDRAWN:
                        return True
                return False
            case LenientThrottlePreferenceStatus.APPROVED:
                return next_ == LenientThrottlePreferenceStatus.REJECTED or next_ == LenientThrottlePreferenceStatus.WITHDRAWN
            case LenientThrottlePreferenceStatus.REJECTED:
                match next_:
                    case LenientThrottlePreferenceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientThrottlePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient throttle preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> LenientThrottlePreference:
        return LenientThrottlePreference(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            source=self.source,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_throttle_preference(code: str, name: str) -> LenientThrottlePreference:
    """Starts a lenient throttle preference in status proposed."""
    return LenientThrottlePreference(
        code=code,
        name=name,
        starts_at=0,
        source="",
        column="",
        status=LenientThrottlePreferenceStatus.PROPOSED,
    )


class LenientThrottlePreferenceRule(Protocol):
    """A rule a lenient throttle preference must pass. Check returns its problems, or none."""

    def check(self, item: LenientThrottlePreference) -> list[str]: ...


@dataclass
class LenientThrottlePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: LenientThrottlePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientThrottlePreferenceRequiredSourceRule:
    message: str

    def check(self, item: LenientThrottlePreference) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientThrottlePreferenceRequiredCodeRule:
    message: str

    def check(self, item: LenientThrottlePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientThrottlePreferenceValidator:
    """Runs every rule of a lenient throttle preference."""

    rules: list[LenientThrottlePreferenceRule]

    def validate(self, item: LenientThrottlePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientThrottlePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientThrottlePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_throttle_preference_validator() -> LenientThrottlePreferenceValidator:
    return LenientThrottlePreferenceValidator(
        rules=[LenientThrottlePreferenceCodePrefixRule(prefix="OPS"), LenientThrottlePreferenceRequiredSourceRule(message="lenient throttle preference needs an entry"), LenientThrottlePreferenceRequiredCodeRule(message="lenient throttle preference needs a value")],
    )


class LenientThrottlePreferenceStore(Protocol):
    """Keeps lenient throttle preferences by code."""

    def find(self, code: str) -> LenientThrottlePreference | None: ...

    def save(self, item: LenientThrottlePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientThrottlePreference]: ...


@dataclass
class MemoryLenientThrottlePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientThrottlePreference]
    order: list[str]

    def find(self, code: str) -> LenientThrottlePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientThrottlePreference) -> None:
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

    def list(self) -> list[LenientThrottlePreference]:
        out: list[LenientThrottlePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_throttle_preference_store() -> LenientThrottlePreferenceStore:
    return MemoryLenientThrottlePreferenceStore(items={}, order=[])


@dataclass
class CachedLenientThrottlePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientThrottlePreferenceStore
    entries: dict[str, LenientThrottlePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientThrottlePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientThrottlePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientThrottlePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientThrottlePreference]:
        return self.inner.list()


def new_cached_lenient_throttle_preference_store(
    inner: MemoryLenientThrottlePreferenceStore,
    ttl: int,
    clock: Clock,
) -> LenientThrottlePreferenceStore:
    return CachedLenientThrottlePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientThrottlePreferenceQuery:
    """Selects lenient throttle preferences. Empty fields match all."""

    source: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientThrottlePreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientThrottlePreference]) -> list[LenientThrottlePreference]:
        matched: list[LenientThrottlePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_throttle_preferences(
    store: LenientThrottlePreferenceStore,
    query: LenientThrottlePreferenceQuery,
) -> list[LenientThrottlePreference]:
    return query.apply(store.list())


@dataclass
class LenientThrottlePreferenceView:
    """How screens and exports show a lenient throttle preference."""

    code_text: str
    name_text: str
    starts_at: str
    source: str
    column: str
    status_label: str


def to_lenient_throttle_preference_view(item: LenientThrottlePreference) -> LenientThrottlePreferenceView:
    return LenientThrottlePreferenceView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        starts_at=str(item.starts_at),
        source=item.source,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_throttle_preference_views(
    items: list[LenientThrottlePreference],
) -> list[LenientThrottlePreferenceView]:
    views: list[LenientThrottlePreferenceView] = []
    for item in items:
        views.append(to_lenient_throttle_preference_view(item))
    return views


def sum_lenient_throttle_preference_view(view: LenientThrottlePreferenceView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


def lenient_throttle_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8660.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8660.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_throttle_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-throttle-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_throttle_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
