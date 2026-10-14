"""View profiles: the record, its validation rules, stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.checkpoint.dimension_slot import DimensionSlot, classify_dimension_slot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ViewProfileStatus(StrEnum):
    """Where a view profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ViewProfile:
    """One view profile, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    threshold: float
    unit: str
    status: ViewProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ViewProfileStatus) -> bool:
        match self.status:
            case ViewProfileStatus.NEW:
                return next_ == ViewProfileStatus.RUNNING
            case ViewProfileStatus.QUEUED:
                match next_:
                    case ViewProfileStatus.RUNNING | ViewProfileStatus.DONE:
                        return True
                return False
            case ViewProfileStatus.RUNNING:
                return next_ == ViewProfileStatus.DONE or next_ == ViewProfileStatus.FAILED
            case ViewProfileStatus.DONE:
                match next_:
                    case ViewProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> ViewProfile:
        return ViewProfile(
            code=self.code,
            title=self.title,
            partition=self.partition,
            threshold=self.threshold,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_view_profile(code: str, title: str) -> ViewProfile:
    """Starts a view profile in status new."""
    return ViewProfile(code=code, title=title, partition="", threshold=0.0, unit="", status=ViewProfileStatus.NEW)


class ViewProfileRule(Protocol):
    """A rule a view profile must pass. Check returns its problems, or none."""

    def check(self, item: ViewProfile) -> list[str]: ...


@dataclass
class ViewProfileUnitLengthRule:
    max_length: int

    def check(self, item: ViewProfile) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewProfileTitleLengthRule:
    max_length: int

    def check(self, item: ViewProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewProfileRequiredUnitRule:
    message: str

    def check(self, item: ViewProfile) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewProfileRequiredPartitionRule:
    message: str

    def check(self, item: ViewProfile) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewProfileCodePrefixRule:
    prefix: str

    def check(self, item: ViewProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewProfileThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ViewProfile) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewProfileValidator:
    """Runs every rule of a view profile."""

    rules: list[ViewProfileRule]

    def validate(self, item: ViewProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_profile_validator() -> ViewProfileValidator:
    return ViewProfileValidator(
        rules=[ViewProfileUnitLengthRule(max_length=86400), ViewProfileTitleLengthRule(max_length=80), ViewProfileRequiredUnitRule(message="view profile needs an entry"), ViewProfileRequiredPartitionRule(message="view profile needs a value"), ViewProfileCodePrefixRule(prefix="OPS"), ViewProfileThresholdRangeRule(min=9.2, max=773.4)],
    )


class ViewProfileStore(Protocol):
    """Keeps view profiles by code."""

    def find(self, code: str) -> ViewProfile | None: ...

    def save(self, item: ViewProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewProfile]: ...


@dataclass
class MemoryViewProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewProfile]
    order: list[str]

    def find(self, code: str) -> ViewProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewProfile) -> None:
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

    def list(self) -> list[ViewProfile]:
        out: list[ViewProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_profile_store() -> ViewProfileStore:
    return MemoryViewProfileStore(items={}, order=[])


@dataclass
class CachedViewProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewProfileStore
    entries: dict[str, ViewProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewProfile]:
        return self.inner.list()


def new_cached_view_profile_store(inner: MemoryViewProfileStore, ttl: int, clock: Clock) -> ViewProfileStore:
    return CachedViewProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewProfileQuery:
    """Selects view profiles. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewProfile]) -> list[ViewProfile]:
        matched: list[ViewProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_profiles(store: ViewProfileStore, query: ViewProfileQuery) -> list[ViewProfile]:
    return query.apply(store.list())


@dataclass
class ViewProfileView:
    """How screens and exports show a view profile."""

    code: str
    title: str
    partition: str
    threshold: str
    unit: str
    status_label: str


def to_view_profile_view(item: ViewProfile) -> ViewProfileView:
    return ViewProfileView(
        code=item.code,
        title=item.title,
        partition=truncate(item.partition, 120),
        threshold=format(item.threshold, ".2f"),
        unit=truncate(item.unit, 80),
        status_label=f"{item.status}".upper(),
    )


def to_view_profile_views(items: list[ViewProfile]) -> list[ViewProfileView]:
    views: list[ViewProfileView] = []
    for item in items:
        views.append(to_view_profile_view(item))
    return views


def sum_view_profile_view(view: ViewProfileView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


def view_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def view_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_view_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def view_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_dimension_slots_for_profile(items: list[DimensionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_view_profiles_from_slot(items: list[DimensionSlot]) -> list[ViewProfile]:
    out: list[ViewProfile] = []
    for item in items:
        derived = new_view_profile(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_view_profile(item: ViewProfile) -> str:
    return classify_dimension_slot(item.measured_value())
