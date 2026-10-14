"""Profile adjustments: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ProfileAdjustmentStatus(StrEnum):
    """Where a profile adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileAdjustment:
    """A profile adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    owner_team: str
    owner_id: str
    summary: str
    ceiling: float
    sample_rate: float
    status: ProfileAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileAdjustmentStatus) -> bool:
        match self.status:
            case ProfileAdjustmentStatus.NEW:
                return next_ == ProfileAdjustmentStatus.QUEUED
            case ProfileAdjustmentStatus.QUEUED:
                match next_:
                    case ProfileAdjustmentStatus.RUNNING | ProfileAdjustmentStatus.DONE:
                        return True
                return False
            case ProfileAdjustmentStatus.RUNNING:
                return next_ == ProfileAdjustmentStatus.FAILED
            case ProfileAdjustmentStatus.DONE:
                return next_ == ProfileAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: ProfileAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.sample_rate * self.drift, 2)

    def copy(self) -> ProfileAdjustment:
        return ProfileAdjustment(
            code=self.code,
            title=self.title,
            drift=self.drift,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            summary=self.summary,
            ceiling=self.ceiling,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_profile_adjustment(code: str, title: str) -> ProfileAdjustment:
    """Starts a profile adjustment in status new."""
    return ProfileAdjustment(
        code=code,
        title=title,
        drift=0.0,
        owner_team="",
        owner_id="",
        summary="",
        ceiling=0.0,
        sample_rate=0.0,
        status=ProfileAdjustmentStatus.NEW,
    )


class ProfileAdjustmentRule(Protocol):
    """A rule a profile adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ProfileAdjustment) -> list[str]: ...


@dataclass
class ProfileAdjustmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ProfileAdjustment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAdjustmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: ProfileAdjustment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ProfileAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileAdjustmentValidator:
    """Runs every rule of a profile adjustment."""

    rules: list[ProfileAdjustmentRule]

    def validate(self, item: ProfileAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_adjustment_validator() -> ProfileAdjustmentValidator:
    return ProfileAdjustmentValidator(
        rules=[ProfileAdjustmentOwnerTeamLengthRule(max_length=255), ProfileAdjustmentOwnerIdLengthRule(max_length=120), ProfileAdjustmentCodePrefixRule(prefix="X")],
    )


class ProfileAdjustmentStore(Protocol):
    """Keeps profile adjustments by code."""

    def find(self, code: str) -> ProfileAdjustment | None: ...

    def save(self, item: ProfileAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileAdjustment]: ...


@dataclass
class MemoryProfileAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileAdjustment]
    order: list[str]

    def find(self, code: str) -> ProfileAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileAdjustment) -> None:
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

    def list(self) -> list[ProfileAdjustment]:
        out: list[ProfileAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_adjustment_store() -> ProfileAdjustmentStore:
    return MemoryProfileAdjustmentStore(items={}, order=[])


@dataclass
class CachedProfileAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileAdjustmentStore
    entries: dict[str, ProfileAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileAdjustment]:
        return self.inner.list()


def new_cached_profile_adjustment_store(
    inner: MemoryProfileAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ProfileAdjustmentStore:
    return CachedProfileAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileAdjustmentQuery:
    """Selects profile adjustments. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileAdjustment]) -> list[ProfileAdjustment]:
        matched: list[ProfileAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_adjustments(
    store: ProfileAdjustmentStore,
    query: ProfileAdjustmentQuery,
) -> list[ProfileAdjustment]:
    return query.apply(store.list())


@dataclass
class ProfileAdjustmentView:
    """How screens and exports show a profile adjustment."""

    code: str
    title: str
    drift: str
    owner_team: str
    owner_id: str
    summary_text: str
    ceiling: str
    sample_rate: str
    status_label: str


def to_profile_adjustment_view(item: ProfileAdjustment) -> ProfileAdjustmentView:
    return ProfileAdjustmentView(
        code=item.code,
        title=item.title,
        drift=format(item.drift, ".2f"),
        owner_team=item.owner_team,
        owner_id=truncate(item.owner_id, 40),
        summary_text=truncate(item.summary, 120),
        ceiling=format(item.ceiling, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_adjustment_views(items: list[ProfileAdjustment]) -> list[ProfileAdjustmentView]:
    views: list[ProfileAdjustmentView] = []
    for item in items:
        views.append(to_profile_adjustment_view(item))
    return views


def sum_profile_adjustment_view(view: ProfileAdjustmentView) -> float:
    parsed_drift = float(view.drift)
    parsed_ceiling = float(view.ceiling)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_drift + parsed_ceiling + parsed_sample_rate


def profile_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def profile_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
