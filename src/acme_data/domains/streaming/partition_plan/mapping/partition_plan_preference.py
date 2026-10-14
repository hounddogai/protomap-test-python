"""Partition plan preferences: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PartitionPlanPreferenceStatus(StrEnum):
    """Where a partition plan preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PartitionPlanPreference:
    """One partition plan preference, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    notes: str
    attributes: dict[str, str]
    created_at: int
    title: str
    archived: bool
    pinned: bool
    region: str
    status: PartitionPlanPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanPreferenceStatus) -> bool:
        match self.status:
            case PartitionPlanPreferenceStatus.CREATED:
                return next_ == PartitionPlanPreferenceStatus.PUBLISHED or next_ == PartitionPlanPreferenceStatus.RETIRED
            case PartitionPlanPreferenceStatus.VALIDATED:
                return next_ == PartitionPlanPreferenceStatus.PUBLISHED or next_ == PartitionPlanPreferenceStatus.RETIRED
            case PartitionPlanPreferenceStatus.PUBLISHED:
                match next_:
                    case PartitionPlanPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.created_at) - float(self.duration_minutes), 2)

    def copy(self) -> PartitionPlanPreference:
        return PartitionPlanPreference(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            attributes=self.attributes,
            created_at=self.created_at,
            title=self.title,
            archived=self.archived,
            pinned=self.pinned,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_partition_plan_preference(code: str, label: str) -> PartitionPlanPreference:
    """Starts a partition plan preference in status created."""
    return PartitionPlanPreference(
        code=code,
        label=label,
        duration_minutes=0,
        notes="",
        attributes={},
        created_at=0,
        title="",
        archived=False,
        pinned=False,
        region="",
        status=PartitionPlanPreferenceStatus.CREATED,
    )


class PartitionPlanPreferenceRule(Protocol):
    """A rule a partition plan preference must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanPreference) -> list[str]: ...


@dataclass
class PartitionPlanPreferenceDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanPreference) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanPreferenceRequiredNotesRule:
    message: str

    def check(self, item: PartitionPlanPreference) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanPreferenceValidator:
    """Runs every rule of a partition plan preference."""

    rules: list[PartitionPlanPreferenceRule]

    def validate(self, item: PartitionPlanPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_preference_validator() -> PartitionPlanPreferenceValidator:
    return PartitionPlanPreferenceValidator(
        rules=[PartitionPlanPreferenceDurationMinutesRangeRule(min=1000, max=3600), PartitionPlanPreferenceRequiredNotesRule(message="partition plan preference needs an entry"), PartitionPlanPreferenceTitleLengthRule(max_length=3600)],
    )


class PartitionPlanPreferenceStore(Protocol):
    """Keeps partition plan preferences by code."""

    def find(self, code: str) -> PartitionPlanPreference | None: ...

    def save(self, item: PartitionPlanPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanPreference]: ...


@dataclass
class MemoryPartitionPlanPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanPreference]
    order: list[str]

    def find(self, code: str) -> PartitionPlanPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanPreference) -> None:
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

    def list(self) -> list[PartitionPlanPreference]:
        out: list[PartitionPlanPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_preference_store() -> PartitionPlanPreferenceStore:
    return MemoryPartitionPlanPreferenceStore(items={}, order=[])


@dataclass
class CachedPartitionPlanPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanPreferenceStore
    entries: dict[str, PartitionPlanPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanPreference]:
        return self.inner.list()


def new_cached_partition_plan_preference_store(
    inner: MemoryPartitionPlanPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanPreferenceStore:
    return CachedPartitionPlanPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanPreferenceQuery:
    """Selects partition plan preferences. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanPreference) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanPreference]) -> list[PartitionPlanPreference]:
        matched: list[PartitionPlanPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_preferences(
    store: PartitionPlanPreferenceStore,
    query: PartitionPlanPreferenceQuery,
) -> list[PartitionPlanPreference]:
    return query.apply(store.list())


@dataclass
class PartitionPlanPreferenceView:
    """How screens and exports show a partition plan preference."""

    code_text: str
    label_text: str
    duration_minutes_text: str
    notes: str
    created_at: str
    title_text: str
    archived: str
    pinned: str
    region_text: str
    status_label: str


def to_partition_plan_preference_view(item: PartitionPlanPreference) -> PartitionPlanPreferenceView:
    return PartitionPlanPreferenceView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        duration_minutes_text=str(item.duration_minutes),
        notes=truncate(item.notes, 80),
        created_at=str(item.created_at),
        title_text=item.title,
        archived=f"{item.archived}",
        pinned=f"{item.pinned}",
        region_text=truncate(item.region, 120),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_preference_views(items: list[PartitionPlanPreference]) -> list[PartitionPlanPreferenceView]:
    views: list[PartitionPlanPreferenceView] = []
    for item in items:
        views.append(to_partition_plan_preference_view(item))
    return views


def sum_partition_plan_preference_view(view: PartitionPlanPreferenceView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_created_at = int(view.created_at)
    return float(parsed_duration_minutes) + float(parsed_created_at)


def merge_partition_plan_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def partition_plan_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63617.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63617.0:
            break
        spent += amount
        accepted += 1
    return accepted
