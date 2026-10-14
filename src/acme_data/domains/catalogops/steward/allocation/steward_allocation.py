"""Steward allocations: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.draft.glossary_term_draft import (
    GlossaryTermDraft,
    classify_glossary_term_draft,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StewardAllocationStatus(StrEnum):
    """Where a steward allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StewardAllocation:
    """One steward allocation, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    checksum: str
    ends_at: int
    discount: float
    owner_team: str
    revision: int
    region: str
    freshness_hours: int
    status: StewardAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StewardAllocationStatus) -> bool:
        match self.status:
            case StewardAllocationStatus.PLANNED:
                return next_ == StewardAllocationStatus.COMPLETED or next_ == StewardAllocationStatus.CANCELLED
            case StewardAllocationStatus.SCHEDULED:
                return next_ == StewardAllocationStatus.CANCELLED
            case StewardAllocationStatus.IN_PROGRESS:
                match next_:
                    case StewardAllocationStatus.COMPLETED | StewardAllocationStatus.CANCELLED:
                        return True
                return False
            case StewardAllocationStatus.COMPLETED:
                match next_:
                    case StewardAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(self.discount + float(self.ends_at), 2)

    def copy(self) -> StewardAllocation:
        return StewardAllocation(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            ends_at=self.ends_at,
            discount=self.discount,
            owner_team=self.owner_team,
            revision=self.revision,
            region=self.region,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_steward_allocation(code: str, label: str) -> StewardAllocation:
    """Starts a steward allocation in status planned."""
    return StewardAllocation(
        code=code,
        label=label,
        duration_minutes=0,
        checksum="",
        ends_at=0,
        discount=0.0,
        owner_team="",
        revision=0,
        region="",
        freshness_hours=0,
        status=StewardAllocationStatus.PLANNED,
    )


class StewardAllocationRule(Protocol):
    """A rule a steward allocation must pass. Check returns its problems, or none."""

    def check(self, item: StewardAllocation) -> list[str]: ...


@dataclass
class StewardAllocationLabelLengthRule:
    max_length: int

    def check(self, item: StewardAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardAllocationDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: StewardAllocation) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardAllocationRequiredOwnerTeamRule:
    message: str

    def check(self, item: StewardAllocation) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardAllocationRequiredCodeRule:
    message: str

    def check(self, item: StewardAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardAllocationCodePrefixRule:
    prefix: str

    def check(self, item: StewardAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardAllocationValidator:
    """Runs every rule of a steward allocation."""

    rules: list[StewardAllocationRule]

    def validate(self, item: StewardAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_allocation_validator() -> StewardAllocationValidator:
    return StewardAllocationValidator(
        rules=[StewardAllocationLabelLengthRule(max_length=1000), StewardAllocationDurationMinutesRangeRule(min=64, max=255), StewardAllocationRequiredOwnerTeamRule(message="steward allocation needs an entry"), StewardAllocationRequiredCodeRule(message="steward allocation needs this field"), StewardAllocationCodePrefixRule(prefix="X")],
    )


class StewardAllocationStore(Protocol):
    """Keeps steward allocations by code."""

    def find(self, code: str) -> StewardAllocation | None: ...

    def save(self, item: StewardAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardAllocation]: ...


@dataclass
class MemoryStewardAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardAllocation]
    order: list[str]

    def find(self, code: str) -> StewardAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardAllocation) -> None:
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

    def list(self) -> list[StewardAllocation]:
        out: list[StewardAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_allocation_store() -> StewardAllocationStore:
    return MemoryStewardAllocationStore(items={}, order=[])


@dataclass
class CachedStewardAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardAllocationStore
    entries: dict[str, StewardAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardAllocation]:
        return self.inner.list()


def new_cached_steward_allocation_store(
    inner: MemoryStewardAllocationStore,
    ttl: int,
    clock: Clock,
) -> StewardAllocationStore:
    return CachedStewardAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardAllocationQuery:
    """Selects steward allocations. Empty fields match all."""

    owner_team: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardAllocation]) -> list[StewardAllocation]:
        matched: list[StewardAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_allocations(
    store: StewardAllocationStore,
    query: StewardAllocationQuery,
) -> list[StewardAllocation]:
    return query.apply(store.list())


class StewardAllocationAdjuster(Protocol):
    """One step of the steward allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardAllocation, value: float) -> float: ...


@dataclass
class OwnerTeamStewardAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: StewardAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStewardAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStewardAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStewardAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardAllocationEngine:
    """Runs the steward allocation steps in order and keeps a trace of each."""

    steps: list[StewardAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardAllocation) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_allocation_engine() -> StewardAllocationEngine:
    return StewardAllocationEngine(
        steps=[OwnerTeamStewardAllocationAdjuster(factors={"south": 1.02, "east": 1.17}), PercentStewardAllocationAdjuster(percent=0.9), TieredStewardAllocationAdjuster(bounds=[2667.0, 3150.0, 3419.0, 5671.0], rates=[1.01, 0.91, 1.05, 0.88]), MinimumStewardAllocationAdjuster(minimum=15.0)],
        trace=[],
        floor=3.4,
        ceiling=80274.3,
    )


@dataclass
class StewardAllocationView:
    """How screens and exports show a steward allocation."""

    code: str
    label: str
    duration_minutes: str
    checksum_text: str
    ends_at: str
    discount: str
    owner_team_text: str
    revision: str
    region_text: str
    freshness_hours: str
    status_label: str


def to_steward_allocation_view(item: StewardAllocation) -> StewardAllocationView:
    return StewardAllocationView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 80),
        duration_minutes=str(item.duration_minutes),
        checksum_text=item.checksum,
        ends_at=str(item.ends_at),
        discount=format(item.discount, ".2f"),
        owner_team_text=item.owner_team,
        revision=str(item.revision),
        region_text=item.region,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_steward_allocation_views(items: list[StewardAllocation]) -> list[StewardAllocationView]:
    views: list[StewardAllocationView] = []
    for item in items:
        views.append(to_steward_allocation_view(item))
    return views


def sum_steward_allocation_view(view: StewardAllocationView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ends_at = int(view.ends_at)
    parsed_discount = float(view.discount)
    return float(parsed_duration_minutes) + float(parsed_ends_at) + parsed_discount


def classify_steward_allocation(score: float) -> str:
    """Names the band a steward allocation score falls in."""
    if score < 17.3:
        return "low"
    if score < 65.1:
        return "high"
    if score < 87.1:
        return "critical"
    return "minimal"


def merge_steward_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_allocation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def steward_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_glossary_term_drafts_for_allocation(items: list[GlossaryTermDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_steward_allocations_from_draft(items: list[GlossaryTermDraft]) -> list[StewardAllocation]:
    out: list[StewardAllocation] = []
    for item in items:
        derived = new_steward_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_steward_allocation(item: StewardAllocation) -> str:
    return classify_glossary_term_draft(item.effective_volume())
