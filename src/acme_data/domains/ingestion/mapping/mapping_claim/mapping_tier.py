"""Mapping tiers: the record, its validation rules, stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.targets.batched_mapping_profile import (
    BatchedMappingProfile,
    batched_mapping_profile_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MappingTierStatus(StrEnum):
    """Where a mapping tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MappingTier:
    """A mapping tier. Its code is unique within a tenant."""

    code: str
    title: str
    revision: int
    pinned: bool
    duration_minutes: int
    description: str
    window_days: int
    accuracy: float
    minimum: float
    model_id: str
    country: str
    status: MappingTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MappingTierStatus) -> bool:
        match self.status:
            case MappingTierStatus.OPEN:
                match next_:
                    case MappingTierStatus.IN_REVIEW | MappingTierStatus.RESOLVED:
                        return True
                return False
            case MappingTierStatus.IN_REVIEW:
                match next_:
                    case MappingTierStatus.RESOLVED | MappingTierStatus.ARCHIVED:
                        return True
                return False
            case MappingTierStatus.RESOLVED:
                match next_:
                    case MappingTierStatus.REOPENED | MappingTierStatus.ARCHIVED:
                        return True
                return False
            case MappingTierStatus.REOPENED:
                return next_ == MappingTierStatus.ARCHIVED
        return False

    def move_to(self, next_: MappingTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.duration_minutes) * self.minimum, 2)

    def copy(self) -> MappingTier:
        return MappingTier(
            code=self.code,
            title=self.title,
            revision=self.revision,
            pinned=self.pinned,
            duration_minutes=self.duration_minutes,
            description=self.description,
            window_days=self.window_days,
            accuracy=self.accuracy,
            minimum=self.minimum,
            model_id=self.model_id,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_mapping_tier(code: str, title: str) -> MappingTier:
    """Starts a mapping tier in status open."""
    return MappingTier(
        code=code,
        title=title,
        revision=0,
        pinned=False,
        duration_minutes=0,
        description="",
        window_days=0,
        accuracy=0.0,
        minimum=0.0,
        model_id="",
        country="",
        status=MappingTierStatus.OPEN,
    )


class MappingTierRule(Protocol):
    """A rule a mapping tier must pass. Check returns its problems, or none."""

    def check(self, item: MappingTier) -> list[str]: ...


@dataclass
class MappingTierDescriptionLengthRule:
    max_length: int

    def check(self, item: MappingTier) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingTierRevisionRangeRule:
    min: int
    max: int

    def check(self, item: MappingTier) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class MappingTierRequiredCodeRule:
    message: str

    def check(self, item: MappingTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingTierRequiredTitleRule:
    message: str

    def check(self, item: MappingTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingTierAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: MappingTier) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingTierDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MappingTier) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingTierValidator:
    """Runs every rule of a mapping tier."""

    rules: list[MappingTierRule]

    def validate(self, item: MappingTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_tier_validator() -> MappingTierValidator:
    return MappingTierValidator(
        rules=[MappingTierDescriptionLengthRule(max_length=255), MappingTierRevisionRangeRule(min=80, max=86400), MappingTierRequiredCodeRule(message="mapping tier needs an entry"), MappingTierRequiredTitleRule(message="mapping tier needs this field"), MappingTierAccuracyRangeRule(min=8.7, max=2873.2), MappingTierDurationMinutesRangeRule(min=80, max=255)],
    )


class MappingTierStore(Protocol):
    """Keeps mapping tiers by code."""

    def find(self, code: str) -> MappingTier | None: ...

    def save(self, item: MappingTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingTier]: ...


@dataclass
class MemoryMappingTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingTier]
    order: list[str]

    def find(self, code: str) -> MappingTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingTier) -> None:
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

    def list(self) -> list[MappingTier]:
        out: list[MappingTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_tier_store() -> MappingTierStore:
    return MemoryMappingTierStore(items={}, order=[])


@dataclass
class CachedMappingTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingTierStore
    entries: dict[str, MappingTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingTier]:
        return self.inner.list()


def new_cached_mapping_tier_store(inner: MemoryMappingTierStore, ttl: int, clock: Clock) -> MappingTierStore:
    return CachedMappingTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingTierQuery:
    """Selects mapping tiers. Empty fields match all."""

    country: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingTier]) -> list[MappingTier]:
        matched: list[MappingTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_tiers(store: MappingTierStore, query: MappingTierQuery) -> list[MappingTier]:
    return query.apply(store.list())


@dataclass
class MappingTierView:
    """How screens and exports show a mapping tier."""

    code: str
    title: str
    revision: str
    pinned: str
    duration_minutes: str
    description_text: str
    window_days: str
    accuracy: str
    minimum: str
    model_id: str
    country: str
    status_label: str


def to_mapping_tier_view(item: MappingTier) -> MappingTierView:
    return MappingTierView(
        code=item.code,
        title=item.title,
        revision=str(item.revision),
        pinned=f"{item.pinned}",
        duration_minutes=str(item.duration_minutes),
        description_text=item.description,
        window_days=str(item.window_days),
        accuracy=format(item.accuracy, ".2f"),
        minimum=format(item.minimum, ".2f"),
        model_id=item.model_id,
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_tier_views(items: list[MappingTier]) -> list[MappingTierView]:
    views: list[MappingTierView] = []
    for item in items:
        views.append(to_mapping_tier_view(item))
    return views


def sum_mapping_tier_view(view: MappingTierView) -> float:
    parsed_revision = int(view.revision)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_window_days = int(view.window_days)
    return float(parsed_revision) + float(parsed_duration_minutes) + float(parsed_window_days)


def mapping_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def mapping_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52373.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52373.0:
            break
        spent += amount
        accepted += 1
    return accepted


def mapping_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_batched_mapping_profiles_for_tier(items: list[BatchedMappingProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_mapping_tiers_from_profile(items: list[BatchedMappingProfile]) -> list[MappingTier]:
    out: list[MappingTier] = []
    for item in items:
        derived = new_mapping_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_mapping_tier(item: MappingTier) -> float:
    return batched_mapping_profile_weight(2, True)
