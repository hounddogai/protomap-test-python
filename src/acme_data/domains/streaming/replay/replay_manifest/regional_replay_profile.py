"""Regional replay profiles: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalReplayProfileStatus(StrEnum):
    """Where a regional replay profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalReplayProfile:
    """A regional replay profile as the replay team keeps it."""

    code: str
    label: str
    pinned: bool
    tags: list[str]
    capacity: int
    feature_name: str
    summary: str
    currency: str
    revision: int
    limit: int
    status: RegionalReplayProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayProfileStatus) -> bool:
        match self.status:
            case RegionalReplayProfileStatus.DRAFT:
                match next_:
                    case RegionalReplayProfileStatus.SUSPENDED | RegionalReplayProfileStatus.CLOSED:
                        return True
                return False
            case RegionalReplayProfileStatus.PENDING:
                return next_ == RegionalReplayProfileStatus.ACTIVE or next_ == RegionalReplayProfileStatus.CLOSED
            case RegionalReplayProfileStatus.ACTIVE:
                return next_ == RegionalReplayProfileStatus.SUSPENDED
            case RegionalReplayProfileStatus.SUSPENDED:
                match next_:
                    case RegionalReplayProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalReplayProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.revision) - float(self.capacity), 2)

    def copy(self) -> RegionalReplayProfile:
        return RegionalReplayProfile(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            tags=self.tags,
            capacity=self.capacity,
            feature_name=self.feature_name,
            summary=self.summary,
            currency=self.currency,
            revision=self.revision,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_replay_profile(code: str, label: str) -> RegionalReplayProfile:
    """Starts a regional replay profile in status draft."""
    return RegionalReplayProfile(
        code=code,
        label=label,
        pinned=False,
        tags=[],
        capacity=0,
        feature_name="",
        summary="",
        currency="",
        revision=0,
        limit=0,
        status=RegionalReplayProfileStatus.DRAFT,
    )


class RegionalReplayProfileRule(Protocol):
    """A rule a regional replay profile must pass. Check returns its problems, or none."""

    def check(self, item: RegionalReplayProfile) -> list[str]: ...


@dataclass
class RegionalReplayProfileFeatureNameLengthRule:
    max_length: int

    def check(self, item: RegionalReplayProfile) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayProfileRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalReplayProfile) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class RegionalReplayProfileRequiredCodeRule:
    message: str

    def check(self, item: RegionalReplayProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayProfileLabelLengthRule:
    max_length: int

    def check(self, item: RegionalReplayProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayProfileValidator:
    """Runs every rule of a regional replay profile."""

    rules: list[RegionalReplayProfileRule]

    def validate(self, item: RegionalReplayProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalReplayProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalReplayProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_replay_profile_validator() -> RegionalReplayProfileValidator:
    return RegionalReplayProfileValidator(
        rules=[RegionalReplayProfileFeatureNameLengthRule(max_length=32), RegionalReplayProfileRevisionRangeRule(min=120, max=86400), RegionalReplayProfileRequiredCodeRule(message="regional replay profile needs an entry"), RegionalReplayProfileLabelLengthRule(max_length=3600)],
    )


class RegionalReplayProfileStore(Protocol):
    """Keeps regional replay profiles by code."""

    def find(self, code: str) -> RegionalReplayProfile | None: ...

    def save(self, item: RegionalReplayProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalReplayProfile]: ...


@dataclass
class MemoryRegionalReplayProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalReplayProfile]
    order: list[str]

    def find(self, code: str) -> RegionalReplayProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalReplayProfile) -> None:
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

    def list(self) -> list[RegionalReplayProfile]:
        out: list[RegionalReplayProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_replay_profile_store() -> RegionalReplayProfileStore:
    return MemoryRegionalReplayProfileStore(items={}, order=[])


@dataclass
class CachedRegionalReplayProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalReplayProfileStore
    entries: dict[str, RegionalReplayProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalReplayProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalReplayProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalReplayProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalReplayProfile]:
        return self.inner.list()


def new_cached_regional_replay_profile_store(
    inner: MemoryRegionalReplayProfileStore,
    ttl: int,
    clock: Clock,
) -> RegionalReplayProfileStore:
    return CachedRegionalReplayProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalReplayProfileQuery:
    """Selects regional replay profiles. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalReplayProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalReplayProfile]) -> list[RegionalReplayProfile]:
        matched: list[RegionalReplayProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_replay_profiles(
    store: RegionalReplayProfileStore,
    query: RegionalReplayProfileQuery,
) -> list[RegionalReplayProfile]:
    return query.apply(store.list())


@dataclass
class RegionalReplayProfileView:
    """How screens and exports show a regional replay profile."""

    code: str
    label: str
    pinned: str
    capacity: str
    feature_name_text: str
    summary_text: str
    currency: str
    revision_text: str
    limit: str
    status_label: str


def to_regional_replay_profile_view(item: RegionalReplayProfile) -> RegionalReplayProfileView:
    return RegionalReplayProfileView(
        code=item.code,
        label=item.label,
        pinned=f"{item.pinned}",
        capacity=str(item.capacity),
        feature_name_text=truncate(item.feature_name, 80),
        summary_text=truncate(item.summary, 64),
        currency=item.currency,
        revision_text=str(item.revision),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_regional_replay_profile_views(items: list[RegionalReplayProfile]) -> list[RegionalReplayProfileView]:
    views: list[RegionalReplayProfileView] = []
    for item in items:
        views.append(to_regional_replay_profile_view(item))
    return views


def sum_regional_replay_profile_view(view: RegionalReplayProfileView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_revision = int(view.revision_text)
    parsed_limit = int(view.limit)
    return float(parsed_capacity) + float(parsed_revision) + float(parsed_limit)


def regional_replay_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_replay_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
