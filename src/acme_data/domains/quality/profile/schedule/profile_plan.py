"""Profile plans: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ProfilePlanStatus(StrEnum):
    """Where a profile plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ProfilePlan:
    """One profile plan, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    tags: list[str]
    score: float
    visible: bool
    duration_minutes: int
    status: ProfilePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfilePlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ProfilePlanStatus) -> bool:
        match self.status:
            case ProfilePlanStatus.CREATED:
                return next_ == ProfilePlanStatus.VALIDATED
            case ProfilePlanStatus.VALIDATED:
                match next_:
                    case ProfilePlanStatus.RETIRED:
                        return True
                return False
            case ProfilePlanStatus.PUBLISHED:
                return next_ == ProfilePlanStatus.RETIRED
        return False

    def move_to(self, next_: ProfilePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'profile plan'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(self.score - float(self.duration_minutes), 2)

    def copy(self) -> ProfilePlan:
        return ProfilePlan(
            code=self.code,
            label=self.label,
            segment=self.segment,
            tags=self.tags,
            score=self.score,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_profile_plan(code: str, label: str) -> ProfilePlan:
    """Starts a profile plan in status created."""
    return ProfilePlan(
        code=code,
        label=label,
        segment="",
        tags=[],
        score=0.0,
        visible=False,
        duration_minutes=0,
        status=ProfilePlanStatus.CREATED,
    )


class ProfilePlanStore(Protocol):
    """Keeps profile plans by code."""

    def find(self, code: str) -> ProfilePlan | None: ...

    def save(self, item: ProfilePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfilePlan]: ...


@dataclass
class MemoryProfilePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfilePlan]
    order: list[str]

    def find(self, code: str) -> ProfilePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfilePlan) -> None:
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

    def list(self) -> list[ProfilePlan]:
        out: list[ProfilePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_plan_store() -> ProfilePlanStore:
    return MemoryProfilePlanStore(items={}, order=[])


@dataclass
class CachedProfilePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfilePlanStore
    entries: dict[str, ProfilePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfilePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfilePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfilePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfilePlan]:
        return self.inner.list()


def new_cached_profile_plan_store(inner: MemoryProfilePlanStore, ttl: int, clock: Clock) -> ProfilePlanStore:
    return CachedProfilePlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfilePlanQuery:
    """Selects profile plans. Empty fields match all."""

    segment: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfilePlan) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfilePlan]) -> list[ProfilePlan]:
        matched: list[ProfilePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_plans(store: ProfilePlanStore, query: ProfilePlanQuery) -> list[ProfilePlan]:
    return query.apply(store.list())


class ProfilePlanStep(Protocol):
    """One step of the profile plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfilePlan, value: float) -> float: ...


@dataclass
class PercentProfilePlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfilePlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapProfilePlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfilePlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentProfilePlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ProfilePlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredProfilePlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfilePlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfilePlanEngine:
    """Runs the profile plan steps in order and keeps a trace of each."""

    steps: list[ProfilePlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ProfilePlan) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfilePlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_profile_plan_engine() -> ProfilePlanEngine:
    return ProfilePlanEngine(
        steps=[PercentProfilePlanAdjuster(percent=1.6), CapProfilePlanAdjuster(cap=19457.0), SegmentProfilePlanAdjuster(factors={"retail": 0.86, "north": 1.18, "online": 0.96}), TieredProfilePlanAdjuster(bounds=[905.0, 1102.0, 2078.0, 5807.0], rates=[1.12, 0.96, 1.0, 1.05])],
        trace=[],
        floor=0.1,
        ceiling=51727.4,
    )


def probe_profile_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13068.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13068.0:
            break
        spent += amount
        accepted += 1
    return accepted


def profile_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
