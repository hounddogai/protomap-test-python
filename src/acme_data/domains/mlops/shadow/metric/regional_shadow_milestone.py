"""Regional shadow milestones: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_quota.default_feature_view_quota import (
    DefaultFeatureViewQuota,
    normalize_default_feature_view_quota_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalShadowMilestoneStatus(StrEnum):
    """Where a regional shadow milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalShadowMilestone:
    """The record of a regional shadow milestone and its current status."""

    code: str
    name: str
    drift: float
    ends_at: int
    batch_size: int
    approved: bool
    budget: float
    country: str
    expires_at: int
    timezone: str
    model_id: str
    status: RegionalShadowMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalShadowMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalShadowMilestoneStatus) -> bool:
        match self.status:
            case RegionalShadowMilestoneStatus.PLANNED:
                match next_:
                    case RegionalShadowMilestoneStatus.IN_PROGRESS | RegionalShadowMilestoneStatus.COMPLETED:
                        return True
                return False
            case RegionalShadowMilestoneStatus.SCHEDULED:
                return next_ == RegionalShadowMilestoneStatus.IN_PROGRESS
            case RegionalShadowMilestoneStatus.IN_PROGRESS:
                match next_:
                    case RegionalShadowMilestoneStatus.COMPLETED | RegionalShadowMilestoneStatus.CANCELLED:
                        return True
                return False
            case RegionalShadowMilestoneStatus.COMPLETED:
                match next_:
                    case RegionalShadowMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalShadowMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional shadow milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_volume(self) -> float:
        return round(self.budget * float(self.expires_at), 2)

    def copy(self) -> RegionalShadowMilestone:
        return RegionalShadowMilestone(
            code=self.code,
            name=self.name,
            drift=self.drift,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            approved=self.approved,
            budget=self.budget,
            country=self.country,
            expires_at=self.expires_at,
            timezone=self.timezone,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_shadow_milestone(code: str, name: str) -> RegionalShadowMilestone:
    """Starts a regional shadow milestone in status planned."""
    return RegionalShadowMilestone(
        code=code,
        name=name,
        drift=0.0,
        ends_at=0,
        batch_size=0,
        approved=False,
        budget=0.0,
        country="",
        expires_at=0,
        timezone="",
        model_id="",
        status=RegionalShadowMilestoneStatus.PLANNED,
    )


class RegionalShadowMilestoneRule(Protocol):
    """A rule a regional shadow milestone must pass. Check returns its problems, or none."""

    def check(self, item: RegionalShadowMilestone) -> list[str]: ...


@dataclass
class RegionalShadowMilestoneNameLengthRule:
    max_length: int

    def check(self, item: RegionalShadowMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalShadowMilestoneRequiredCodeRule:
    message: str

    def check(self, item: RegionalShadowMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalShadowMilestoneRequiredTimezoneRule:
    message: str

    def check(self, item: RegionalShadowMilestone) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalShadowMilestoneBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalShadowMilestone) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalShadowMilestoneCountryLengthRule:
    max_length: int

    def check(self, item: RegionalShadowMilestone) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalShadowMilestoneTimezoneLengthRule:
    max_length: int

    def check(self, item: RegionalShadowMilestone) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalShadowMilestoneValidator:
    """Runs every rule of a regional shadow milestone."""

    rules: list[RegionalShadowMilestoneRule]

    def validate(self, item: RegionalShadowMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalShadowMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalShadowMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_shadow_milestone_validator() -> RegionalShadowMilestoneValidator:
    return RegionalShadowMilestoneValidator(
        rules=[RegionalShadowMilestoneNameLengthRule(max_length=120), RegionalShadowMilestoneRequiredCodeRule(message="regional shadow milestone needs a value"), RegionalShadowMilestoneRequiredTimezoneRule(message="regional shadow milestone needs this field"), RegionalShadowMilestoneBudgetRangeRule(min=2.7, max=1991.1), RegionalShadowMilestoneCountryLengthRule(max_length=16), RegionalShadowMilestoneTimezoneLengthRule(max_length=120)],
    )


class RegionalShadowMilestoneStore(Protocol):
    """Keeps regional shadow milestones by code."""

    def find(self, code: str) -> RegionalShadowMilestone | None: ...

    def save(self, item: RegionalShadowMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalShadowMilestone]: ...


@dataclass
class MemoryRegionalShadowMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalShadowMilestone]
    order: list[str]

    def find(self, code: str) -> RegionalShadowMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalShadowMilestone) -> None:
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

    def list(self) -> list[RegionalShadowMilestone]:
        out: list[RegionalShadowMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_shadow_milestone_store() -> RegionalShadowMilestoneStore:
    return MemoryRegionalShadowMilestoneStore(items={}, order=[])


@dataclass
class CachedRegionalShadowMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalShadowMilestoneStore
    entries: dict[str, RegionalShadowMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalShadowMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalShadowMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalShadowMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalShadowMilestone]:
        return self.inner.list()


def new_cached_regional_shadow_milestone_store(
    inner: MemoryRegionalShadowMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RegionalShadowMilestoneStore:
    return CachedRegionalShadowMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalShadowMilestoneQuery:
    """Selects regional shadow milestones. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalShadowMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalShadowMilestone]) -> list[RegionalShadowMilestone]:
        matched: list[RegionalShadowMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_shadow_milestones(
    store: RegionalShadowMilestoneStore,
    query: RegionalShadowMilestoneQuery,
) -> list[RegionalShadowMilestone]:
    return query.apply(store.list())


class RegionalShadowMilestoneStep(Protocol):
    """One step of the regional shadow milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalShadowMilestone, value: float) -> float: ...


@dataclass
class CapRegionalShadowMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalShadowMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalShadowMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalShadowMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalShadowMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalShadowMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalShadowMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalShadowMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalShadowMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalShadowMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryRegionalShadowMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RegionalShadowMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalShadowMilestoneEngine:
    """Runs the regional shadow milestone steps in order and keeps a trace of each."""

    steps: list[RegionalShadowMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalShadowMilestone) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalShadowMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_shadow_milestone_engine(flags: Registry) -> RegionalShadowMilestoneEngine:
    return RegionalShadowMilestoneEngine(
        steps=[CapRegionalShadowMilestoneAdjuster(cap=28751.0), MinimumRegionalShadowMilestoneAdjuster(minimum=14.5), PercentRegionalShadowMilestoneAdjuster(percent=-10.2), FlaggedRegionalShadowMilestoneAdjuster(flags=flags, flag="regional-shadow-milestone-tiered", percent=-6.8), RoundingRegionalShadowMilestoneAdjuster(step=0.05), CountryRegionalShadowMilestoneAdjuster(factors={"north": 1.14, "west": 1.37, "central": 1.21})],
        trace=[],
        floor=0.1,
        ceiling=33071.5,
    )


def merge_regional_shadow_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_shadow_milestone(score: float) -> str:
    """Names the band a regional shadow milestone score falls in."""
    if score < 58.2:
        return "high"
    if score < 73.7:
        return "critical"
    return "elevated"


def regional_shadow_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69716.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69716.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_shadow_milestone_code(code: str) -> str:
    """Puts a regional shadow milestone code in its canonical RSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSM-"):
        return clean
    return f"RSM-{clean.replace(' ', '-')}"


def summarize_default_feature_view_quotas_for_milestone(items: list[DefaultFeatureViewQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_regional_shadow_milestones_from_quota(
    items: list[DefaultFeatureViewQuota],
) -> list[RegionalShadowMilestone]:
    out: list[RegionalShadowMilestone] = []
    for item in items:
        derived = new_regional_shadow_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_regional_shadow_milestone(item: RegionalShadowMilestone) -> str:
    return normalize_default_feature_view_quota_code(item.code)
