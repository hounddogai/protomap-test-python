"""View mappings: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rolling_path_rollup.batched_join_path_entry import (
    BatchedJoinPathEntry,
    batched_join_path_entry_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ViewMappingStatus(StrEnum):
    """Where a view mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewMapping:
    """A view mapping as the view team keeps it."""

    code: str
    name: str
    owner_team: str
    region: str
    label: str
    grace_days: int
    updated_at: int
    version: int
    status: ViewMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewMappingStatus) -> bool:
        match self.status:
            case ViewMappingStatus.IDLE:
                return next_ == ViewMappingStatus.READY or next_ == ViewMappingStatus.DRAINING
            case ViewMappingStatus.WARMING:
                match next_:
                    case ViewMappingStatus.DRAINING:
                        return True
                return False
            case ViewMappingStatus.READY:
                match next_:
                    case ViewMappingStatus.STOPPED:
                        return True
                return False
            case ViewMappingStatus.DRAINING:
                return next_ == ViewMappingStatus.STOPPED
        return False

    def move_to(self, next_: ViewMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) * float(self.version), 2)

    def copy(self) -> ViewMapping:
        return ViewMapping(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            region=self.region,
            label=self.label,
            grace_days=self.grace_days,
            updated_at=self.updated_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_view_mapping(code: str, name: str) -> ViewMapping:
    """Starts a view mapping in status idle."""
    return ViewMapping(
        code=code,
        name=name,
        owner_team="",
        region="",
        label="",
        grace_days=0,
        updated_at=0,
        version=0,
        status=ViewMappingStatus.IDLE,
    )


class ViewMappingRule(Protocol):
    """A rule a view mapping must pass. Check returns its problems, or none."""

    def check(self, item: ViewMapping) -> list[str]: ...


@dataclass
class ViewMappingGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ViewMapping) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ViewMappingVersionRangeRule:
    min: int
    max: int

    def check(self, item: ViewMapping) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewMappingAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: ViewMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is out of range"]
        return []


@dataclass
class ViewMappingRequiredCodeRule:
    message: str

    def check(self, item: ViewMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewMappingRequiredRegionRule:
    message: str

    def check(self, item: ViewMapping) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewMappingValidator:
    """Runs every rule of a view mapping."""

    rules: list[ViewMappingRule]

    def validate(self, item: ViewMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_mapping_validator() -> ViewMappingValidator:
    return ViewMappingValidator(
        rules=[ViewMappingGraceDaysRangeRule(min=16, max=64), ViewMappingVersionRangeRule(min=16, max=86400), ViewMappingAllowedOwnerTeamRule(allowed=["batched", "regional", "scheduled"]), ViewMappingRequiredCodeRule(message="view mapping needs this field"), ViewMappingRequiredRegionRule(message="view mapping needs a value")],
    )


class ViewMappingStore(Protocol):
    """Keeps view mappings by code."""

    def find(self, code: str) -> ViewMapping | None: ...

    def save(self, item: ViewMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewMapping]: ...


@dataclass
class MemoryViewMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewMapping]
    order: list[str]

    def find(self, code: str) -> ViewMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewMapping) -> None:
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

    def list(self) -> list[ViewMapping]:
        out: list[ViewMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_mapping_store() -> ViewMappingStore:
    return MemoryViewMappingStore(items={}, order=[])


@dataclass
class CachedViewMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewMappingStore
    entries: dict[str, ViewMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewMapping]:
        return self.inner.list()


def new_cached_view_mapping_store(inner: MemoryViewMappingStore, ttl: int, clock: Clock) -> ViewMappingStore:
    return CachedViewMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewMappingQuery:
    """Selects view mappings. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewMapping) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewMapping]) -> list[ViewMapping]:
        matched: list[ViewMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_mappings(store: ViewMappingStore, query: ViewMappingQuery) -> list[ViewMapping]:
    return query.apply(store.list())


class ViewMappingStep(Protocol):
    """One step of the view mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewMapping, value: float) -> float: ...


@dataclass
class CapViewMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamViewMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ViewMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentViewMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingViewMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ViewMappingEngine:
    """Runs the view mapping steps in order and keeps a trace of each."""

    steps: list[ViewMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ViewMapping) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_view_mapping_engine() -> ViewMappingEngine:
    return ViewMappingEngine(
        steps=[CapViewMappingAdjuster(cap=45793.0), OwnerTeamViewMappingAdjuster(factors={"north": 1.27, "central": 1.21}), PercentViewMappingAdjuster(percent=13.2), RoundingViewMappingAdjuster(step=0.5)],
        trace=[],
        floor=3.2,
        ceiling=40811.4,
    )


@dataclass
class ViewMappingView:
    """How screens and exports show a view mapping."""

    code: str
    name: str
    owner_team_text: str
    region_text: str
    label: str
    grace_days: str
    updated_at: str
    version: str
    status_label: str


def to_view_mapping_view(item: ViewMapping) -> ViewMappingView:
    return ViewMappingView(
        code=truncate(item.code, 40),
        name=item.name,
        owner_team_text=item.owner_team,
        region_text=item.region,
        label=item.label,
        grace_days=str(item.grace_days),
        updated_at=str(item.updated_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_view_mapping_views(items: list[ViewMapping]) -> list[ViewMappingView]:
    views: list[ViewMappingView] = []
    for item in items:
        views.append(to_view_mapping_view(item))
    return views


def sum_view_mapping_view(view: ViewMappingView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_updated_at = int(view.updated_at)
    parsed_version = int(view.version)
    return float(parsed_grace_days) + float(parsed_updated_at) + float(parsed_version)


def merge_view_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_view_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_join_path_entries_for_mapping(items: list[BatchedJoinPathEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_view_mappings_from_entry(items: list[BatchedJoinPathEntry]) -> list[ViewMapping]:
    out: list[ViewMapping] = []
    for item in items:
        derived = new_view_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_view_mapping(item: ViewMapping) -> float:
    return batched_join_path_entry_weight(9, True)
