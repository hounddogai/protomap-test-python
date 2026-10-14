"""Experiment profiles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class ExperimentProfileStatus(StrEnum):
    """Where a experiment profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExperimentProfile:
    """A experiment profile. Its code is unique within a tenant."""

    code: str
    label: str
    locale: str
    grace_days: int
    created_at: int
    source: str
    active: bool
    category: str
    status: ExperimentProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExperimentProfileStatus) -> bool:
        match self.status:
            case ExperimentProfileStatus.OPEN:
                match next_:
                    case ExperimentProfileStatus.IN_REVIEW:
                        return True
                return False
            case ExperimentProfileStatus.IN_REVIEW:
                return next_ == ExperimentProfileStatus.RESOLVED
            case ExperimentProfileStatus.RESOLVED:
                match next_:
                    case ExperimentProfileStatus.ARCHIVED:
                        return True
                return False
            case ExperimentProfileStatus.REOPENED:
                return next_ == ExperimentProfileStatus.ARCHIVED
        return False

    def move_to(self, next_: ExperimentProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'experiment profile'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.created_at) + float(self.grace_days), 2)

    def copy(self) -> ExperimentProfile:
        return ExperimentProfile(
            code=self.code,
            label=self.label,
            locale=self.locale,
            grace_days=self.grace_days,
            created_at=self.created_at,
            source=self.source,
            active=self.active,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_experiment_profile(code: str, label: str) -> ExperimentProfile:
    """Starts a experiment profile in status open."""
    return ExperimentProfile(
        code=code,
        label=label,
        locale="",
        grace_days=0,
        created_at=0,
        source="",
        active=False,
        category="",
        status=ExperimentProfileStatus.OPEN,
    )


class ExperimentProfileRule(Protocol):
    """A rule a experiment profile must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentProfile) -> list[str]: ...


@dataclass
class ExperimentProfileRequiredLocaleRule:
    message: str

    def check(self, item: ExperimentProfile) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentProfileGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentProfile) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ExperimentProfileLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentProfileValidator:
    """Runs every rule of a experiment profile."""

    rules: list[ExperimentProfileRule]

    def validate(self, item: ExperimentProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_profile_validator() -> ExperimentProfileValidator:
    return ExperimentProfileValidator(
        rules=[ExperimentProfileRequiredLocaleRule(message="experiment profile needs a value"), ExperimentProfileGraceDaysRangeRule(min=32, max=3600), ExperimentProfileLabelLengthRule(max_length=255)],
    )


class ExperimentProfileStore(Protocol):
    """Keeps experiment profiles by code."""

    def find(self, code: str) -> ExperimentProfile | None: ...

    def save(self, item: ExperimentProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentProfile]: ...


@dataclass
class MemoryExperimentProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentProfile]
    order: list[str]

    def find(self, code: str) -> ExperimentProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentProfile) -> None:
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

    def list(self) -> list[ExperimentProfile]:
        out: list[ExperimentProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_profile_store() -> ExperimentProfileStore:
    return MemoryExperimentProfileStore(items={}, order=[])


@dataclass
class CachedExperimentProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentProfileStore
    entries: dict[str, ExperimentProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentProfile]:
        return self.inner.list()


def new_cached_experiment_profile_store(
    inner: MemoryExperimentProfileStore,
    ttl: int,
    clock: Clock,
) -> ExperimentProfileStore:
    return CachedExperimentProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentProfileQuery:
    """Selects experiment profiles. Empty fields match all."""

    locale: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentProfile) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentProfile]) -> list[ExperimentProfile]:
        matched: list[ExperimentProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_profiles(
    store: ExperimentProfileStore,
    query: ExperimentProfileQuery,
) -> list[ExperimentProfile]:
    return query.apply(store.list())


class ExperimentProfileModifier(Protocol):
    """One step of the experiment profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentProfile, value: float) -> float: ...


@dataclass
class PercentExperimentProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExperimentProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExperimentProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExperimentProfileCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ExperimentProfile, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class TieredExperimentProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExperimentProfileEngine:
    """Runs the experiment profile steps in order and keeps a trace of each."""

    steps: list[ExperimentProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentProfile) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ExperimentProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_profile_engine(flags: Registry) -> ExperimentProfileEngine:
    return ExperimentProfileEngine(
        steps=[PercentExperimentProfileAdjuster(percent=-4.4), FlaggedExperimentProfileAdjuster(flags=flags, flag="experiment-profile-default", percent=-7.5), CapExperimentProfileAdjuster(cap=20527.0), ExperimentProfileCreatedAtOffsetAdjuster(weight=0.6), TieredExperimentProfileAdjuster(bounds=[2563.0, 3021.0, 3263.0, 9625.0], rates=[0.91, 1.16, 0.81, 1.13])],
        trace=[],
        floor=1.9,
        ceiling=10636.4,
    )


@dataclass
class ExperimentProfileDesk:
    """Moves experiment profiles through their life cycle and keeps a journal of what it did."""

    store: ExperimentProfileStore
    validator: ExperimentProfileValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentProfileStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentProfileStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment profile {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_experiment_profile_desk(
    store: ExperimentProfileStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentProfileDesk:
    return ExperimentProfileDesk(
        store=store,
        validator=default_experiment_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_profile_engine(flags),
    )


def normalize_experiment_profile_code(code: str) -> str:
    """Puts a experiment profile code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def experiment_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96518.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96518.0:
            break
        spent += amount
        accepted += 1
    return accepted
