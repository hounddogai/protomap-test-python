"""Feature view preferences: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FeatureViewPreferenceStatus(StrEnum):
    """Where a feature view preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewPreference:
    """A feature view preference. Its code is unique within a tenant."""

    code: str
    title: str
    freshness_hours: int
    threshold: float
    starts_at: int
    source: str
    phone: str
    weight: float
    label: str
    status: FeatureViewPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewPreferenceStatus) -> bool:
        match self.status:
            case FeatureViewPreferenceStatus.PLANNED:
                return next_ == FeatureViewPreferenceStatus.CANCELLED
            case FeatureViewPreferenceStatus.SCHEDULED:
                return next_ == FeatureViewPreferenceStatus.COMPLETED
            case FeatureViewPreferenceStatus.IN_PROGRESS:
                match next_:
                    case FeatureViewPreferenceStatus.COMPLETED | FeatureViewPreferenceStatus.CANCELLED:
                        return True
                return False
            case FeatureViewPreferenceStatus.COMPLETED:
                return next_ == FeatureViewPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(self.weight - self.threshold, 2)

    def copy(self) -> FeatureViewPreference:
        return FeatureViewPreference(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            threshold=self.threshold,
            starts_at=self.starts_at,
            source=self.source,
            phone=self.phone,
            weight=self.weight,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_feature_view_preference(code: str, title: str) -> FeatureViewPreference:
    """Starts a feature view preference in status planned."""
    return FeatureViewPreference(
        code=code,
        title=title,
        freshness_hours=0,
        threshold=0.0,
        starts_at=0,
        source="",
        phone="",
        weight=0.0,
        label="",
        status=FeatureViewPreferenceStatus.PLANNED,
    )


class FeatureViewPreferenceRule(Protocol):
    """A rule a feature view preference must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewPreference) -> list[str]: ...


@dataclass
class FeatureViewPreferenceThresholdRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewPreference) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewPreferenceRequiredSourceRule:
    message: str

    def check(self, item: FeatureViewPreference) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewPreferenceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewPreference) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewPreferenceValidator:
    """Runs every rule of a feature view preference."""

    rules: list[FeatureViewPreferenceRule]

    def validate(self, item: FeatureViewPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_preference_validator() -> FeatureViewPreferenceValidator:
    return FeatureViewPreferenceValidator(
        rules=[FeatureViewPreferenceThresholdRangeRule(min=6.3, max=4428.0), FeatureViewPreferenceRequiredSourceRule(message="feature view preference needs an entry"), FeatureViewPreferenceFreshnessHoursRangeRule(min=255, max=86400)],
    )


class FeatureViewPreferenceStore(Protocol):
    """Keeps feature view preferences by code."""

    def find(self, code: str) -> FeatureViewPreference | None: ...

    def save(self, item: FeatureViewPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewPreference]: ...


@dataclass
class MemoryFeatureViewPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewPreference]
    order: list[str]

    def find(self, code: str) -> FeatureViewPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewPreference) -> None:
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

    def list(self) -> list[FeatureViewPreference]:
        out: list[FeatureViewPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_preference_store() -> FeatureViewPreferenceStore:
    return MemoryFeatureViewPreferenceStore(items={}, order=[])


@dataclass
class CachedFeatureViewPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewPreferenceStore
    entries: dict[str, FeatureViewPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewPreference]:
        return self.inner.list()


def new_cached_feature_view_preference_store(
    inner: MemoryFeatureViewPreferenceStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewPreferenceStore:
    return CachedFeatureViewPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewPreferenceQuery:
    """Selects feature view preferences. Empty fields match all."""

    source: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewPreference]) -> list[FeatureViewPreference]:
        matched: list[FeatureViewPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_preferences(
    store: FeatureViewPreferenceStore,
    query: FeatureViewPreferenceQuery,
) -> list[FeatureViewPreference]:
    return query.apply(store.list())


class FeatureViewPreferenceAdjuster(Protocol):
    """One step of the feature view preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewPreference, value: float) -> float: ...


@dataclass
class TieredFeatureViewPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFeatureViewPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFeatureViewPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FeatureViewPreferenceWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: FeatureViewPreference, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentFeatureViewPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewPreferenceEngine:
    """Runs the feature view preference steps in order and keeps a trace of each."""

    steps: list[FeatureViewPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FeatureViewPreference) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[FeatureViewPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_feature_view_preference_engine(flags: Registry) -> FeatureViewPreferenceEngine:
    return FeatureViewPreferenceEngine(
        steps=[TieredFeatureViewPreferenceAdjuster(bounds=[80.0, 190.0, 6190.0, 9161.0], rates=[0.92, 0.81, 0.97, 1.01]), FlaggedFeatureViewPreferenceAdjuster(flags=flags, flag="feature-view-preference-adaptive", percent=9.8), RoundingFeatureViewPreferenceAdjuster(step=5.0), FeatureViewPreferenceWeightOffsetAdjuster(weight=0.98), PercentFeatureViewPreferenceAdjuster(percent=-7.5)],
        trace=[],
        floor=2.0,
        ceiling=73614.0,
    )


@dataclass
class FeatureViewPreferenceDesk:
    """Moves feature view preferences through their life cycle and keeps a journal of what it did."""

    store: FeatureViewPreferenceStore
    validator: FeatureViewPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewPreferenceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewPreferenceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view preference {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_feature_view_preference_desk(
    store: FeatureViewPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> FeatureViewPreferenceDesk:
    return FeatureViewPreferenceDesk(
        store=store,
        validator=default_feature_view_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_preference_engine(flags),
    )


def feature_view_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75750.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75750.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_feature_view_preference(score: float) -> str:
    """Names the band a feature view preference score falls in."""
    if score < 6.2:
        return "watch"
    if score < 16.6:
        return "minimal"
    if score < 42.4:
        return "low"
    return "critical"


def feature_view_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_feature_view_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
