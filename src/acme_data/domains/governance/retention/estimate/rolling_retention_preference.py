"""Rolling retention preferences: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.preference.retention_policy import (
    RetentionPolicy,
    retention_policy_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingRetentionPreferenceStatus(StrEnum):
    """Where a rolling retention preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingRetentionPreference:
    """A rolling retention preference. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    category: str
    summary: str
    floor_value: float
    priority: int
    channel: str
    starts_at: int
    status: RollingRetentionPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRetentionPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingRetentionPreferenceStatus) -> bool:
        match self.status:
            case RollingRetentionPreferenceStatus.NEW:
                return next_ == RollingRetentionPreferenceStatus.QUEUED or next_ == RollingRetentionPreferenceStatus.DONE
            case RollingRetentionPreferenceStatus.QUEUED:
                match next_:
                    case RollingRetentionPreferenceStatus.RUNNING | RollingRetentionPreferenceStatus.DONE:
                        return True
                return False
            case RollingRetentionPreferenceStatus.RUNNING:
                return next_ == RollingRetentionPreferenceStatus.DONE or next_ == RollingRetentionPreferenceStatus.FAILED
            case RollingRetentionPreferenceStatus.DONE:
                return next_ == RollingRetentionPreferenceStatus.FAILED
        return False

    def move_to(self, next_: RollingRetentionPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling retention preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling retention preference'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) * self.floor_value, 2)

    def copy(self) -> RollingRetentionPreference:
        return RollingRetentionPreference(
            code=self.code,
            name=self.name,
            phone=self.phone,
            category=self.category,
            summary=self.summary,
            floor_value=self.floor_value,
            priority=self.priority,
            channel=self.channel,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_retention_preference(code: str, name: str) -> RollingRetentionPreference:
    """Starts a rolling retention preference in status new."""
    return RollingRetentionPreference(
        code=code,
        name=name,
        phone="",
        category="",
        summary="",
        floor_value=0.0,
        priority=0,
        channel="",
        starts_at=0,
        status=RollingRetentionPreferenceStatus.NEW,
    )


class RollingRetentionPreferenceRule(Protocol):
    """A rule a rolling retention preference must pass. Check returns its problems, or none."""

    def check(self, item: RollingRetentionPreference) -> list[str]: ...


@dataclass
class RollingRetentionPreferenceRequiredPhoneRule:
    message: str

    def check(self, item: RollingRetentionPreference) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRetentionPreferenceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RollingRetentionPreference) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RollingRetentionPreferenceStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingRetentionPreference) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RollingRetentionPreferenceRequiredCodeRule:
    message: str

    def check(self, item: RollingRetentionPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRetentionPreferenceRequiredNameRule:
    message: str

    def check(self, item: RollingRetentionPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRetentionPreferenceValidator:
    """Runs every rule of a rolling retention preference."""

    rules: list[RollingRetentionPreferenceRule]

    def validate(self, item: RollingRetentionPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingRetentionPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingRetentionPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_retention_preference_validator() -> RollingRetentionPreferenceValidator:
    return RollingRetentionPreferenceValidator(
        rules=[RollingRetentionPreferenceRequiredPhoneRule(message="rolling retention preference needs an entry"), RollingRetentionPreferenceFloorValueRangeRule(min=7.3, max=1600.8), RollingRetentionPreferenceStartsAtRangeRule(min=32, max=3600), RollingRetentionPreferenceRequiredCodeRule(message="rolling retention preference needs an entry"), RollingRetentionPreferenceRequiredNameRule(message="rolling retention preference needs this field")],
    )


class RollingRetentionPreferenceStore(Protocol):
    """Keeps rolling retention preferences by code."""

    def find(self, code: str) -> RollingRetentionPreference | None: ...

    def save(self, item: RollingRetentionPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRetentionPreference]: ...


@dataclass
class MemoryRollingRetentionPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRetentionPreference]
    order: list[str]

    def find(self, code: str) -> RollingRetentionPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRetentionPreference) -> None:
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

    def list(self) -> list[RollingRetentionPreference]:
        out: list[RollingRetentionPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_retention_preference_store() -> RollingRetentionPreferenceStore:
    return MemoryRollingRetentionPreferenceStore(items={}, order=[])


@dataclass
class CachedRollingRetentionPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRetentionPreferenceStore
    entries: dict[str, RollingRetentionPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRetentionPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRetentionPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRetentionPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRetentionPreference]:
        return self.inner.list()


def new_cached_rolling_retention_preference_store(
    inner: MemoryRollingRetentionPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RollingRetentionPreferenceStore:
    return CachedRollingRetentionPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRetentionPreferenceQuery:
    """Selects rolling retention preferences. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRetentionPreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRetentionPreference]) -> list[RollingRetentionPreference]:
        matched: list[RollingRetentionPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_retention_preferences(
    store: RollingRetentionPreferenceStore,
    query: RollingRetentionPreferenceQuery,
) -> list[RollingRetentionPreference]:
    return query.apply(store.list())


@dataclass
class RollingRetentionPreferenceView:
    """How screens and exports show a rolling retention preference."""

    code: str
    name: str
    phone_text: str
    category: str
    summary: str
    floor_value: str
    priority_text: str
    channel_text: str
    starts_at: str
    status_label: str


def to_rolling_retention_preference_view(item: RollingRetentionPreference) -> RollingRetentionPreferenceView:
    return RollingRetentionPreferenceView(
        code=item.code,
        name=item.name,
        phone_text=item.phone,
        category=item.category,
        summary=item.summary,
        floor_value=format(item.floor_value, ".2f"),
        priority_text=str(item.priority),
        channel_text=truncate(item.channel, 120),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_retention_preference_views(
    items: list[RollingRetentionPreference],
) -> list[RollingRetentionPreferenceView]:
    views: list[RollingRetentionPreferenceView] = []
    for item in items:
        views.append(to_rolling_retention_preference_view(item))
    return views


def sum_rolling_retention_preference_view(view: RollingRetentionPreferenceView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_priority = int(view.priority_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_floor_value + float(parsed_priority) + float(parsed_starts_at)


def merge_rolling_retention_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_retention_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49678.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49678.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_retention_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-retention-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_retention_policies_for_preference(items: list[RetentionPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rolling_retention_preferences_from_policy(
    items: list[RetentionPolicy],
) -> list[RollingRetentionPreference]:
    out: list[RollingRetentionPreference] = []
    for item in items:
        derived = new_rolling_retention_preference(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_rolling_retention_preference(item: RollingRetentionPreference) -> float:
    return retention_policy_weight(4, True)
