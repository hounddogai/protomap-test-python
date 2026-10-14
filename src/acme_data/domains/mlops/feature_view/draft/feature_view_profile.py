"""Feature view profiles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FeatureViewProfileStatus(StrEnum):
    """Where a feature view profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewProfile:
    """A feature view profile. Its code is unique within a tenant."""

    code: str
    name: str
    timezone: str
    attempts: int
    locale: str
    approved: bool
    score: float
    status: FeatureViewProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewProfileStatus) -> bool:
        match self.status:
            case FeatureViewProfileStatus.PLANNED:
                return next_ == FeatureViewProfileStatus.CANCELLED
            case FeatureViewProfileStatus.SCHEDULED:
                match next_:
                    case FeatureViewProfileStatus.IN_PROGRESS:
                        return True
                return False
            case FeatureViewProfileStatus.IN_PROGRESS:
                return next_ == FeatureViewProfileStatus.COMPLETED or next_ == FeatureViewProfileStatus.CANCELLED
            case FeatureViewProfileStatus.COMPLETED:
                return next_ == FeatureViewProfileStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(self.score - float(self.attempts), 2)

    def copy(self) -> FeatureViewProfile:
        return FeatureViewProfile(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            attempts=self.attempts,
            locale=self.locale,
            approved=self.approved,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_feature_view_profile(code: str, name: str) -> FeatureViewProfile:
    """Starts a feature view profile in status planned."""
    return FeatureViewProfile(
        code=code,
        name=name,
        timezone="",
        attempts=0,
        locale="",
        approved=False,
        score=0.0,
        status=FeatureViewProfileStatus.PLANNED,
    )


class FeatureViewProfileStore(Protocol):
    """Keeps feature view profiles by code."""

    def find(self, code: str) -> FeatureViewProfile | None: ...

    def save(self, item: FeatureViewProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewProfile]: ...


@dataclass
class MemoryFeatureViewProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewProfile]
    order: list[str]

    def find(self, code: str) -> FeatureViewProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewProfile) -> None:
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

    def list(self) -> list[FeatureViewProfile]:
        out: list[FeatureViewProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_profile_store() -> FeatureViewProfileStore:
    return MemoryFeatureViewProfileStore(items={}, order=[])


@dataclass
class CachedFeatureViewProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewProfileStore
    entries: dict[str, FeatureViewProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewProfile]:
        return self.inner.list()


def new_cached_feature_view_profile_store(
    inner: MemoryFeatureViewProfileStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewProfileStore:
    return CachedFeatureViewProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewProfileQuery:
    """Selects feature view profiles. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewProfile) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewProfile]) -> list[FeatureViewProfile]:
        matched: list[FeatureViewProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_profiles(
    store: FeatureViewProfileStore,
    query: FeatureViewProfileQuery,
) -> list[FeatureViewProfile]:
    return query.apply(store.list())


class FeatureViewProfileModifier(Protocol):
    """One step of the feature view profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewProfile, value: float) -> float: ...


@dataclass
class RoundingFeatureViewProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFeatureViewProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFeatureViewProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewProfileScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: FeatureViewProfile, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FeatureViewProfileEngine:
    """Runs the feature view profile steps in order and keeps a trace of each."""

    steps: list[FeatureViewProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewProfile) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_profile_engine() -> FeatureViewProfileEngine:
    return FeatureViewProfileEngine(
        steps=[RoundingFeatureViewProfileAdjuster(step=0.25), MinimumFeatureViewProfileAdjuster(minimum=36.0), PercentFeatureViewProfileAdjuster(percent=22.5), FeatureViewProfileScoreOffsetAdjuster(weight=0.52)],
        trace=[],
        floor=2.2,
        ceiling=69130.7,
    )


@dataclass
class FeatureViewProfileView:
    """How screens and exports show a feature view profile."""

    code: str
    name: str
    timezone: str
    attempts_text: str
    locale: str
    approved_text: str
    score: str
    status_label: str


def to_feature_view_profile_view(item: FeatureViewProfile) -> FeatureViewProfileView:
    return FeatureViewProfileView(
        code=item.code,
        name=item.name,
        timezone=item.timezone,
        attempts_text=str(item.attempts),
        locale=item.locale,
        approved_text=f"{item.approved}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_profile_views(items: list[FeatureViewProfile]) -> list[FeatureViewProfileView]:
    views: list[FeatureViewProfileView] = []
    for item in items:
        views.append(to_feature_view_profile_view(item))
    return views


def sum_feature_view_profile_view(view: FeatureViewProfileView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_score = float(view.score)
    return float(parsed_attempts) + parsed_score


def feature_view_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def feature_view_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_feature_view_profile(score: float) -> str:
    """Names the band a feature view profile score falls in."""
    if score < 7.6:
        return "minimal"
    if score < 21.2:
        return "medium"
    if score < 55.9:
        return "elevated"
    if score < 76.6:
        return "critical"
    return "high"


def feature_view_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97944.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97944.0:
            break
        spent += amount
        accepted += 1
    return accepted
