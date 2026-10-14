"""Experiment preferences: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExperimentPreferenceStatus(StrEnum):
    """Where a experiment preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExperimentPreference:
    """A experiment preference as the experiment team keeps it."""

    code: str
    title: str
    label: str
    expires_at: int
    partition: str
    null_ratio: float
    tags: list[str]
    floor_value: float
    status: ExperimentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentPreferenceStatus) -> bool:
        match self.status:
            case ExperimentPreferenceStatus.CREATED:
                return next_ == ExperimentPreferenceStatus.VALIDATED or next_ == ExperimentPreferenceStatus.RETIRED
            case ExperimentPreferenceStatus.VALIDATED:
                return next_ == ExperimentPreferenceStatus.PUBLISHED
            case ExperimentPreferenceStatus.PUBLISHED:
                return next_ == ExperimentPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: ExperimentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(self.floor_value * self.null_ratio, 2)

    def copy(self) -> ExperimentPreference:
        return ExperimentPreference(
            code=self.code,
            title=self.title,
            label=self.label,
            expires_at=self.expires_at,
            partition=self.partition,
            null_ratio=self.null_ratio,
            tags=self.tags,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_experiment_preference(code: str, title: str) -> ExperimentPreference:
    """Starts a experiment preference in status created."""
    return ExperimentPreference(
        code=code,
        title=title,
        label="",
        expires_at=0,
        partition="",
        null_ratio=0.0,
        tags=[],
        floor_value=0.0,
        status=ExperimentPreferenceStatus.CREATED,
    )


class ExperimentPreferenceRule(Protocol):
    """A rule a experiment preference must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentPreference) -> list[str]: ...


@dataclass
class ExperimentPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: ExperimentPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPreferenceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ExperimentPreference) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ExperimentPreferenceValidator:
    """Runs every rule of a experiment preference."""

    rules: list[ExperimentPreferenceRule]

    def validate(self, item: ExperimentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_preference_validator() -> ExperimentPreferenceValidator:
    return ExperimentPreferenceValidator(
        rules=[ExperimentPreferenceLabelLengthRule(max_length=120), ExperimentPreferenceTitleLengthRule(max_length=3600), ExperimentPreferenceTagsLimitRule(max_count=255, banned=["adaptive", "adaptive", "legacy"])],
    )


class ExperimentPreferenceStore(Protocol):
    """Keeps experiment preferences by code."""

    def find(self, code: str) -> ExperimentPreference | None: ...

    def save(self, item: ExperimentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentPreference]: ...


@dataclass
class MemoryExperimentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentPreference]
    order: list[str]

    def find(self, code: str) -> ExperimentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentPreference) -> None:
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

    def list(self) -> list[ExperimentPreference]:
        out: list[ExperimentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_preference_store() -> ExperimentPreferenceStore:
    return MemoryExperimentPreferenceStore(items={}, order=[])


@dataclass
class CachedExperimentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentPreferenceStore
    entries: dict[str, ExperimentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentPreference]:
        return self.inner.list()


def new_cached_experiment_preference_store(
    inner: MemoryExperimentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ExperimentPreferenceStore:
    return CachedExperimentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentPreferenceQuery:
    """Selects experiment preferences. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentPreference]) -> list[ExperimentPreference]:
        matched: list[ExperimentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_preferences(
    store: ExperimentPreferenceStore,
    query: ExperimentPreferenceQuery,
) -> list[ExperimentPreference]:
    return query.apply(store.list())


class ExperimentPreferenceAdjuster(Protocol):
    """One step of the experiment preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentPreference, value: float) -> float: ...


@dataclass
class ExperimentPreferenceFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ExperimentPreference, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentExperimentPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExperimentPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleExperimentPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExperimentPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExperimentPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExperimentPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentPreferenceEngine:
    """Runs the experiment preference steps in order and keeps a trace of each."""

    steps: list[ExperimentPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExperimentPreference) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ExperimentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_experiment_preference_engine(flags: Registry) -> ExperimentPreferenceEngine:
    return ExperimentPreferenceEngine(
        steps=[ExperimentPreferenceFloorValueOffsetAdjuster(weight=1.91), PercentExperimentPreferenceAdjuster(percent=-17.9), CapExperimentPreferenceAdjuster(cap=3128.0), TitleExperimentPreferenceAdjuster(factors={"west": 0.94, "central": 1.1, "east": 1.26}), MinimumExperimentPreferenceAdjuster(minimum=28.6), FlaggedExperimentPreferenceAdjuster(flags=flags, flag="experiment-preference-seasonal", percent=-8.8)],
        trace=[],
        floor=1.0,
        ceiling=32902.1,
    )


def probe_experiment_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def experiment_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def experiment_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16674.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16674.0:
            break
        spent += amount
        accepted += 1
    return accepted
