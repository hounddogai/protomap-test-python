"""Capped incident preferences: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_manifest.seasonal_check_run_plan import (
    SeasonalCheckRunPlan,
    normalize_seasonal_check_run_plan_code,
)
from acme_data.domains.quality.incident.request.manual_incident_profile import classify_manual_incident_profile
from acme_data.domains.quality.incident.request.weighted_incident_request import WeightedIncidentRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CappedIncidentPreferenceStatus(StrEnum):
    """Where a capped incident preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedIncidentPreference:
    """The record of a capped incident preference and its current status."""

    code: str
    label: str
    capacity: int
    duration_minutes: int
    updated_at: int
    category: str
    quantity: int
    description: str
    external_ref: str
    owner_team: str
    limit: int
    status: CappedIncidentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentPreferenceStatus) -> bool:
        match self.status:
            case CappedIncidentPreferenceStatus.DRAFT:
                return next_ == CappedIncidentPreferenceStatus.ACTIVE or next_ == CappedIncidentPreferenceStatus.CLOSED
            case CappedIncidentPreferenceStatus.PENDING:
                return next_ == CappedIncidentPreferenceStatus.ACTIVE or next_ == CappedIncidentPreferenceStatus.CLOSED
            case CappedIncidentPreferenceStatus.ACTIVE:
                return next_ == CappedIncidentPreferenceStatus.CLOSED
            case CappedIncidentPreferenceStatus.SUSPENDED:
                match next_:
                    case CappedIncidentPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIncidentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped incident preference'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.quantity) * float(self.limit), 2)

    def copy(self) -> CappedIncidentPreference:
        return CappedIncidentPreference(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            category=self.category,
            quantity=self.quantity,
            description=self.description,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_incident_preference(code: str, label: str) -> CappedIncidentPreference:
    """Starts a capped incident preference in status draft."""
    return CappedIncidentPreference(
        code=code,
        label=label,
        capacity=0,
        duration_minutes=0,
        updated_at=0,
        category="",
        quantity=0,
        description="",
        external_ref="",
        owner_team="",
        limit=0,
        status=CappedIncidentPreferenceStatus.DRAFT,
    )


class CappedIncidentPreferenceRule(Protocol):
    """A rule a capped incident preference must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentPreference) -> list[str]: ...


@dataclass
class CappedIncidentPreferenceQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentPreference) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentPreferenceDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentPreference) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class CappedIncidentPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: CappedIncidentPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedIncidentPreferenceDescriptionLengthRule:
    max_length: int

    def check(self, item: CappedIncidentPreference) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIncidentPreferenceRequiredLabelRule:
    message: str

    def check(self, item: CappedIncidentPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentPreferenceValidator:
    """Runs every rule of a capped incident preference."""

    rules: list[CappedIncidentPreferenceRule]

    def validate(self, item: CappedIncidentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedIncidentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_preference_validator() -> CappedIncidentPreferenceValidator:
    return CappedIncidentPreferenceValidator(
        rules=[CappedIncidentPreferenceQuantityRangeRule(min=80, max=3600), CappedIncidentPreferenceDurationMinutesRangeRule(min=32, max=3600), CappedIncidentPreferenceCodePrefixRule(prefix="ACM"), CappedIncidentPreferenceDescriptionLengthRule(max_length=16), CappedIncidentPreferenceRequiredLabelRule(message="capped incident preference needs a value")],
    )


class CappedIncidentPreferenceStore(Protocol):
    """Keeps capped incident preferences by code."""

    def find(self, code: str) -> CappedIncidentPreference | None: ...

    def save(self, item: CappedIncidentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIncidentPreference]: ...


@dataclass
class MemoryCappedIncidentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIncidentPreference]
    order: list[str]

    def find(self, code: str) -> CappedIncidentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIncidentPreference) -> None:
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

    def list(self) -> list[CappedIncidentPreference]:
        out: list[CappedIncidentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_incident_preference_store() -> CappedIncidentPreferenceStore:
    return MemoryCappedIncidentPreferenceStore(items={}, order=[])


@dataclass
class CachedCappedIncidentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIncidentPreferenceStore
    entries: dict[str, CappedIncidentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIncidentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIncidentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIncidentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIncidentPreference]:
        return self.inner.list()


def new_cached_capped_incident_preference_store(
    inner: MemoryCappedIncidentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> CappedIncidentPreferenceStore:
    return CachedCappedIncidentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIncidentPreferenceQuery:
    """Selects capped incident preferences. Empty fields match all."""

    category: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIncidentPreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIncidentPreference]) -> list[CappedIncidentPreference]:
        matched: list[CappedIncidentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_incident_preferences(
    store: CappedIncidentPreferenceStore,
    query: CappedIncidentPreferenceQuery,
) -> list[CappedIncidentPreference]:
    return query.apply(store.list())


class CappedIncidentPreferenceAdjuster(Protocol):
    """One step of the capped incident preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIncidentPreference, value: float) -> float: ...


@dataclass
class CappedIncidentPreferenceDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CappedIncidentPreference, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class FlaggedCappedIncidentPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedIncidentPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedIncidentPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedIncidentPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedIncidentPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedIncidentPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedIncidentPreferenceEngine:
    """Runs the capped incident preference steps in order and keeps a trace of each."""

    steps: list[CappedIncidentPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedIncidentPreference) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedIncidentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_incident_preference_engine(flags: Registry) -> CappedIncidentPreferenceEngine:
    return CappedIncidentPreferenceEngine(
        steps=[CappedIncidentPreferenceDurationMinutesOffsetAdjuster(weight=1.77), FlaggedCappedIncidentPreferenceAdjuster(flags=flags, flag="capped-incident-preference-capped", percent=0.8), MinimumCappedIncidentPreferenceAdjuster(minimum=30.2), TieredCappedIncidentPreferenceAdjuster(bounds=[445.0, 2470.0, 6638.0], rates=[0.84, 1.17, 0.9])],
        trace=[],
        floor=4.8,
        ceiling=58905.8,
    )


@dataclass
class CappedIncidentPreferenceView:
    """How screens and exports show a capped incident preference."""

    code: str
    label_text: str
    capacity: str
    duration_minutes: str
    updated_at_text: str
    category_text: str
    quantity: str
    description: str
    external_ref: str
    owner_team_text: str
    limit: str
    status_label: str


def to_capped_incident_preference_view(item: CappedIncidentPreference) -> CappedIncidentPreferenceView:
    return CappedIncidentPreferenceView(
        code=item.code,
        label_text=truncate(item.label, 80),
        capacity=str(item.capacity),
        duration_minutes=str(item.duration_minutes),
        updated_at_text=str(item.updated_at),
        category_text=item.category,
        quantity=str(item.quantity),
        description=item.description,
        external_ref=item.external_ref,
        owner_team_text=item.owner_team,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_capped_incident_preference_views(
    items: list[CappedIncidentPreference],
) -> list[CappedIncidentPreferenceView]:
    views: list[CappedIncidentPreferenceView] = []
    for item in items:
        views.append(to_capped_incident_preference_view(item))
    return views


def sum_capped_incident_preference_view(view: CappedIncidentPreferenceView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_capacity) + float(parsed_duration_minutes) + float(parsed_updated_at)


def classify_capped_incident_preference(score: float) -> str:
    """Names the band a capped incident preference score falls in."""
    if score < 5.8:
        return "critical"
    if score < 6.8:
        return "elevated"
    if score < 94.4:
        return "high"
    return "low"


def capped_incident_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78692.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78692.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_incident_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_weighted_incident_requests_for_preference(items: list[WeightedIncidentRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_capped_incident_preferences_from_request(
    items: list[WeightedIncidentRequest],
) -> list[CappedIncidentPreference]:
    out: list[CappedIncidentPreference] = []
    for item in items:
        derived = new_capped_incident_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_capped_incident_preference(item: CappedIncidentPreference) -> str:
    return classify_manual_incident_profile(item.effective_value())


def summarize_seasonal_check_run_plans_for_preference(items: list[SeasonalCheckRunPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_capped_incident_preferences_from_plan(
    items: list[SeasonalCheckRunPlan],
) -> list[CappedIncidentPreference]:
    out: list[CappedIncidentPreference] = []
    for item in items:
        derived = new_capped_incident_preference(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_capped_incident_preference_extra(item: CappedIncidentPreference) -> str:
    return normalize_seasonal_check_run_plan_code(item.code)
