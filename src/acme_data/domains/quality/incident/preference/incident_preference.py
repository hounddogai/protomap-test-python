"""Incident preferences: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.schedule.rolling_profile_audit import (
    RollingProfileAudit,
    normalize_rolling_profile_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class IncidentPreferenceStatus(StrEnum):
    """Where a incident preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IncidentPreference:
    """A incident preference. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    checksum: str
    category: str
    region: str
    status: IncidentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IncidentPreferenceStatus) -> bool:
        match self.status:
            case IncidentPreferenceStatus.IDLE:
                match next_:
                    case IncidentPreferenceStatus.WARMING | IncidentPreferenceStatus.STOPPED:
                        return True
                return False
            case IncidentPreferenceStatus.WARMING:
                return next_ == IncidentPreferenceStatus.DRAINING
            case IncidentPreferenceStatus.READY:
                return next_ == IncidentPreferenceStatus.DRAINING or next_ == IncidentPreferenceStatus.STOPPED
            case IncidentPreferenceStatus.DRAINING:
                match next_:
                    case IncidentPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> IncidentPreference:
        return IncidentPreference(
            code=self.code,
            name=self.name,
            budget=self.budget,
            checksum=self.checksum,
            category=self.category,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_incident_preference(code: str, name: str) -> IncidentPreference:
    """Starts a incident preference in status idle."""
    return IncidentPreference(
        code=code,
        name=name,
        budget=0.0,
        checksum="",
        category="",
        region="",
        status=IncidentPreferenceStatus.IDLE,
    )


class IncidentPreferenceRule(Protocol):
    """A rule a incident preference must pass. Check returns its problems, or none."""

    def check(self, item: IncidentPreference) -> list[str]: ...


@dataclass
class IncidentPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: IncidentPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentPreferenceRequiredNameRule:
    message: str

    def check(self, item: IncidentPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentPreferenceRequiredChecksumRule:
    message: str

    def check(self, item: IncidentPreference) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentPreferenceValidator:
    """Runs every rule of a incident preference."""

    rules: list[IncidentPreferenceRule]

    def validate(self, item: IncidentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_preference_validator() -> IncidentPreferenceValidator:
    return IncidentPreferenceValidator(
        rules=[IncidentPreferenceCodeLengthRule(max_length=1000), IncidentPreferenceRequiredNameRule(message="incident preference needs a value"), IncidentPreferenceRequiredChecksumRule(message="incident preference needs this field")],
    )


class IncidentPreferenceStore(Protocol):
    """Keeps incident preferences by code."""

    def find(self, code: str) -> IncidentPreference | None: ...

    def save(self, item: IncidentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentPreference]: ...


@dataclass
class MemoryIncidentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentPreference]
    order: list[str]

    def find(self, code: str) -> IncidentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentPreference) -> None:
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

    def list(self) -> list[IncidentPreference]:
        out: list[IncidentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_preference_store() -> IncidentPreferenceStore:
    return MemoryIncidentPreferenceStore(items={}, order=[])


@dataclass
class CachedIncidentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentPreferenceStore
    entries: dict[str, IncidentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentPreference]:
        return self.inner.list()


def new_cached_incident_preference_store(
    inner: MemoryIncidentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> IncidentPreferenceStore:
    return CachedIncidentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IncidentPreferenceQuery:
    """Selects incident preferences. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentPreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentPreference]) -> list[IncidentPreference]:
        matched: list[IncidentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_preferences(
    store: IncidentPreferenceStore,
    query: IncidentPreferenceQuery,
) -> list[IncidentPreference]:
    return query.apply(store.list())


class IncidentPreferenceAdjuster(Protocol):
    """One step of the incident preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentPreference, value: float) -> float: ...


@dataclass
class FlaggedIncidentPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIncidentPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingIncidentPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIncidentPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentIncidentPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryIncidentPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: IncidentPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentPreferenceEngine:
    """Runs the incident preference steps in order and keeps a trace of each."""

    steps: list[IncidentPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentPreference) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_preference_engine(flags: Registry) -> IncidentPreferenceEngine:
    return IncidentPreferenceEngine(
        steps=[FlaggedIncidentPreferenceAdjuster(flags=flags, flag="incident-preference-legacy", percent=6.7), CapIncidentPreferenceAdjuster(cap=28692.0), RoundingIncidentPreferenceAdjuster(step=0.5), TieredIncidentPreferenceAdjuster(bounds=[7583.0, 9201.0, 9255.0], rates=[1.07, 0.81, 0.83]), PercentIncidentPreferenceAdjuster(percent=-13.1), CategoryIncidentPreferenceAdjuster(factors={"retail": 0.73, "east": 1.01})],
        trace=[],
        floor=4.3,
        ceiling=40179.2,
    )


@dataclass
class IncidentPreferenceView:
    """How screens and exports show a incident preference."""

    code: str
    name: str
    budget: str
    checksum: str
    category: str
    region: str
    status_label: str


def to_incident_preference_view(item: IncidentPreference) -> IncidentPreferenceView:
    return IncidentPreferenceView(
        code=item.code,
        name=truncate(item.name, 64),
        budget=format(item.budget, ".2f"),
        checksum=truncate(item.checksum, 120),
        category=item.category,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_incident_preference_views(items: list[IncidentPreference]) -> list[IncidentPreferenceView]:
    views: list[IncidentPreferenceView] = []
    for item in items:
        views.append(to_incident_preference_view(item))
    return views


def sum_incident_preference_view(view: IncidentPreferenceView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


def merge_incident_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def incident_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_incident_preference(score: float) -> str:
    """Names the band a incident preference score falls in."""
    if score < 10.4:
        return "medium"
    if score < 39.3:
        return "critical"
    return "high"


def summarize_rolling_profile_audits_for_preference(items: list[RollingProfileAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_incident_preferences_from_audit(items: list[RollingProfileAudit]) -> list[IncidentPreference]:
    out: list[IncidentPreference] = []
    for item in items:
        derived = new_incident_preference(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_incident_preference(item: IncidentPreference) -> str:
    return normalize_rolling_profile_audit_code(item.code)
