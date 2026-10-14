"""Classification profiles: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.entry.steward_entry import StewardEntry, steward_entry_weight
from acme_data.domains.catalogops.tag_policy.mapping.tag_policy_milestone import TagPolicyMilestone
from acme_data.domains.catalogops.tag_policy.mapping.tag_policy_profile import tag_policy_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationProfileStatus(StrEnum):
    """Where a classification profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ClassificationProfile:
    """A classification profile as the classification team keeps it."""

    code: str
    title: str
    weight: float
    starts_at: int
    dataset_id: str
    column: str
    category: str
    status: ClassificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ClassificationProfileStatus) -> bool:
        match self.status:
            case ClassificationProfileStatus.PLANNED:
                return next_ == ClassificationProfileStatus.SCHEDULED or next_ == ClassificationProfileStatus.CANCELLED
            case ClassificationProfileStatus.SCHEDULED:
                return next_ == ClassificationProfileStatus.IN_PROGRESS
            case ClassificationProfileStatus.IN_PROGRESS:
                match next_:
                    case ClassificationProfileStatus.COMPLETED | ClassificationProfileStatus.CANCELLED:
                        return True
                return False
            case ClassificationProfileStatus.COMPLETED:
                return next_ == ClassificationProfileStatus.CANCELLED
        return False

    def move_to(self, next_: ClassificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'classification profile'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.starts_at) + self.weight, 2)

    def copy(self) -> ClassificationProfile:
        return ClassificationProfile(
            code=self.code,
            title=self.title,
            weight=self.weight,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            column=self.column,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_classification_profile(code: str, title: str) -> ClassificationProfile:
    """Starts a classification profile in status planned."""
    return ClassificationProfile(
        code=code,
        title=title,
        weight=0.0,
        starts_at=0,
        dataset_id="",
        column="",
        category="",
        status=ClassificationProfileStatus.PLANNED,
    )


class ClassificationProfileRule(Protocol):
    """A rule a classification profile must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationProfile) -> list[str]: ...


@dataclass
class ClassificationProfileTitleLengthRule:
    max_length: int

    def check(self, item: ClassificationProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationProfileWeightRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationProfile) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationProfileRequiredCodeRule:
    message: str

    def check(self, item: ClassificationProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationProfileColumnLengthRule:
    max_length: int

    def check(self, item: ClassificationProfile) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationProfileDatasetIdLengthRule:
    max_length: int

    def check(self, item: ClassificationProfile) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationProfileRequiredTitleRule:
    message: str

    def check(self, item: ClassificationProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationProfileValidator:
    """Runs every rule of a classification profile."""

    rules: list[ClassificationProfileRule]

    def validate(self, item: ClassificationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_profile_validator() -> ClassificationProfileValidator:
    return ClassificationProfileValidator(
        rules=[ClassificationProfileTitleLengthRule(max_length=120), ClassificationProfileWeightRangeRule(min=5.8, max=3232.2), ClassificationProfileRequiredCodeRule(message="classification profile needs this field"), ClassificationProfileColumnLengthRule(max_length=255), ClassificationProfileDatasetIdLengthRule(max_length=16), ClassificationProfileRequiredTitleRule(message="classification profile needs an entry")],
    )


class ClassificationProfileStore(Protocol):
    """Keeps classification profiles by code."""

    def find(self, code: str) -> ClassificationProfile | None: ...

    def save(self, item: ClassificationProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationProfile]: ...


@dataclass
class MemoryClassificationProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationProfile]
    order: list[str]

    def find(self, code: str) -> ClassificationProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationProfile) -> None:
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

    def list(self) -> list[ClassificationProfile]:
        out: list[ClassificationProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_profile_store() -> ClassificationProfileStore:
    return MemoryClassificationProfileStore(items={}, order=[])


@dataclass
class CachedClassificationProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationProfileStore
    entries: dict[str, ClassificationProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationProfile]:
        return self.inner.list()


def new_cached_classification_profile_store(
    inner: MemoryClassificationProfileStore,
    ttl: int,
    clock: Clock,
) -> ClassificationProfileStore:
    return CachedClassificationProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationProfileQuery:
    """Selects classification profiles. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationProfile) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationProfile]) -> list[ClassificationProfile]:
        matched: list[ClassificationProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_profiles(
    store: ClassificationProfileStore,
    query: ClassificationProfileQuery,
) -> list[ClassificationProfile]:
    return query.apply(store.list())


class ClassificationProfileAdjuster(Protocol):
    """One step of the classification profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationProfile, value: float) -> float: ...


@dataclass
class CapClassificationProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumClassificationProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentClassificationProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredClassificationProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingClassificationProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryClassificationProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ClassificationProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ClassificationProfileEngine:
    """Runs the classification profile steps in order and keeps a trace of each."""

    steps: list[ClassificationProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationProfile) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_profile_engine() -> ClassificationProfileEngine:
    return ClassificationProfileEngine(
        steps=[CapClassificationProfileAdjuster(cap=37083.0), MinimumClassificationProfileAdjuster(minimum=28.9), PercentClassificationProfileAdjuster(percent=-6.1), TieredClassificationProfileAdjuster(bounds=[893.0, 2150.0, 5357.0, 8827.0], rates=[1.12, 0.95, 1.08, 0.88]), RoundingClassificationProfileAdjuster(step=0.5), CategoryClassificationProfileAdjuster(factors={"east": 0.82, "north": 0.88})],
        trace=[],
        floor=0.4,
        ceiling=23444.5,
    )


@dataclass
class ClassificationProfileReport:
    """Totals of classification profiles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_classification_profile_report(
    title: str,
    items: list[ClassificationProfile],
    clock: Clock,
) -> ClassificationProfileReport:
    groups: dict[str, list[ClassificationProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ClassificationProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classification_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classification_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classification_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classification_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4150.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4150.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tag_policy_milestones_for_profile(items: list[TagPolicyMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_classification_profiles_from_milestone(items: list[TagPolicyMilestone]) -> list[ClassificationProfile]:
    out: list[ClassificationProfile] = []
    for item in items:
        derived = new_classification_profile(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_classification_profile(item: ClassificationProfile) -> float:
    return tag_policy_profile_weight(3, True)


def summarize_steward_entries_for_profile(items: list[StewardEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_classification_profiles_from_entry(items: list[StewardEntry]) -> list[ClassificationProfile]:
    out: list[ClassificationProfile] = []
    for item in items:
        derived = new_classification_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_classification_profile(item: ClassificationProfile) -> float:
    return steward_entry_weight(6, True)
