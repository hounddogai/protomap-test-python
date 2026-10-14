"""Topic profiles: the record, its stores, calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.manifests.dead_letter_manifest import (
    normalize_dead_letter_manifest_code,
)
from acme_data.domains.streaming.dead_letter.manifests.dead_letter_plan import DeadLetterPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TopicProfileStatus(StrEnum):
    """Where a topic profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TopicProfile:
    """The record of a topic profile and its current status."""

    code: str
    label: str
    maximum: float
    retries: int
    unit: str
    source: str
    pinned: bool
    notes: str
    phone: str
    status: TopicProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TopicProfileStatus) -> bool:
        match self.status:
            case TopicProfileStatus.CREATED:
                match next_:
                    case TopicProfileStatus.VALIDATED | TopicProfileStatus.PUBLISHED:
                        return True
                return False
            case TopicProfileStatus.VALIDATED:
                match next_:
                    case TopicProfileStatus.PUBLISHED | TopicProfileStatus.RETIRED:
                        return True
                return False
            case TopicProfileStatus.PUBLISHED:
                match next_:
                    case TopicProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(self.maximum * float(self.retries), 2)

    def copy(self) -> TopicProfile:
        return TopicProfile(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            retries=self.retries,
            unit=self.unit,
            source=self.source,
            pinned=self.pinned,
            notes=self.notes,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_topic_profile(code: str, label: str) -> TopicProfile:
    """Starts a topic profile in status created."""
    return TopicProfile(
        code=code,
        label=label,
        maximum=0.0,
        retries=0,
        unit="",
        source="",
        pinned=False,
        notes="",
        phone="",
        status=TopicProfileStatus.CREATED,
    )


class TopicProfileStore(Protocol):
    """Keeps topic profiles by code."""

    def find(self, code: str) -> TopicProfile | None: ...

    def save(self, item: TopicProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicProfile]: ...


@dataclass
class MemoryTopicProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicProfile]
    order: list[str]

    def find(self, code: str) -> TopicProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicProfile) -> None:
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

    def list(self) -> list[TopicProfile]:
        out: list[TopicProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_profile_store() -> TopicProfileStore:
    return MemoryTopicProfileStore(items={}, order=[])


@dataclass
class CachedTopicProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicProfileStore
    entries: dict[str, TopicProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicProfile]:
        return self.inner.list()


def new_cached_topic_profile_store(inner: MemoryTopicProfileStore, ttl: int, clock: Clock) -> TopicProfileStore:
    return CachedTopicProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicProfileQuery:
    """Selects topic profiles. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicProfile]) -> list[TopicProfile]:
        matched: list[TopicProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_profiles(store: TopicProfileStore, query: TopicProfileQuery) -> list[TopicProfile]:
    return query.apply(store.list())


class TopicProfileStep(Protocol):
    """One step of the topic profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicProfile, value: float) -> float: ...


@dataclass
class TopicProfileMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: TopicProfile, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FlaggedTopicProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTopicProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTopicProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitTopicProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TopicProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TopicProfileEngine:
    """Runs the topic profile steps in order and keeps a trace of each."""

    steps: list[TopicProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicProfile) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_profile_engine(flags: Registry) -> TopicProfileEngine:
    return TopicProfileEngine(
        steps=[TopicProfileMaximumOffsetAdjuster(weight=0.07), FlaggedTopicProfileAdjuster(flags=flags, flag="topic-profile-legacy", percent=-5.2), PercentTopicProfileAdjuster(percent=-5.1), RoundingTopicProfileAdjuster(step=1.0), UnitTopicProfileAdjuster(factors={"west": 1.03, "central": 1.33})],
        trace=[],
        floor=0.3,
        ceiling=95939.1,
    )


@dataclass
class TopicProfileView:
    """How screens and exports show a topic profile."""

    code: str
    label: str
    maximum: str
    retries_text: str
    unit: str
    source_text: str
    pinned_text: str
    notes: str
    phone: str
    status_label: str


def to_topic_profile_view(item: TopicProfile) -> TopicProfileView:
    return TopicProfileView(
        code=item.code,
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        retries_text=str(item.retries),
        unit=item.unit,
        source_text=item.source,
        pinned_text=f"{item.pinned}",
        notes=truncate(item.notes, 120),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_topic_profile_views(items: list[TopicProfile]) -> list[TopicProfileView]:
    views: list[TopicProfileView] = []
    for item in items:
        views.append(to_topic_profile_view(item))
    return views


def sum_topic_profile_view(view: TopicProfileView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_retries = int(view.retries_text)
    return parsed_maximum + float(parsed_retries)


def topic_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def topic_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_topic_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_dead_letter_plans_for_profile(items: list[DeadLetterPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_topic_profiles_from_plan(items: list[DeadLetterPlan]) -> list[TopicProfile]:
    out: list[TopicProfile] = []
    for item in items:
        derived = new_topic_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_topic_profile(item: TopicProfile) -> str:
    return normalize_dead_letter_manifest_code(item.code)
