"""Seasonal topic assignments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_manifest import ConsumerLagManifest
from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_plan import classify_consumer_lag_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalTopicAssignmentStatus(StrEnum):
    """Where a seasonal topic assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalTopicAssignment:
    """The record of a seasonal topic assignment and its current status."""

    code: str
    label: str
    segment: str
    column: str
    version: int
    updated_at: int
    null_ratio: float
    owner_team: str
    status: SeasonalTopicAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTopicAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTopicAssignmentStatus) -> bool:
        match self.status:
            case SeasonalTopicAssignmentStatus.NEW:
                return next_ == SeasonalTopicAssignmentStatus.QUEUED or next_ == SeasonalTopicAssignmentStatus.RUNNING
            case SeasonalTopicAssignmentStatus.QUEUED:
                return next_ == SeasonalTopicAssignmentStatus.RUNNING or next_ == SeasonalTopicAssignmentStatus.DONE
            case SeasonalTopicAssignmentStatus.RUNNING:
                return next_ == SeasonalTopicAssignmentStatus.FAILED
            case SeasonalTopicAssignmentStatus.DONE:
                return next_ == SeasonalTopicAssignmentStatus.FAILED
        return False

    def move_to(self, next_: SeasonalTopicAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal topic assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.updated_at) + self.null_ratio, 2)

    def copy(self) -> SeasonalTopicAssignment:
        return SeasonalTopicAssignment(
            code=self.code,
            label=self.label,
            segment=self.segment,
            column=self.column,
            version=self.version,
            updated_at=self.updated_at,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_topic_assignment(code: str, label: str) -> SeasonalTopicAssignment:
    """Starts a seasonal topic assignment in status new."""
    return SeasonalTopicAssignment(
        code=code,
        label=label,
        segment="",
        column="",
        version=0,
        updated_at=0,
        null_ratio=0.0,
        owner_team="",
        status=SeasonalTopicAssignmentStatus.NEW,
    )


class SeasonalTopicAssignmentRule(Protocol):
    """A rule a seasonal topic assignment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTopicAssignment) -> list[str]: ...


@dataclass
class SeasonalTopicAssignmentRequiredLabelRule:
    message: str

    def check(self, item: SeasonalTopicAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTopicAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalTopicAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTopicAssignmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalTopicAssignment) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalTopicAssignmentVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalTopicAssignment) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class SeasonalTopicAssignmentRequiredColumnRule:
    message: str

    def check(self, item: SeasonalTopicAssignment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTopicAssignmentValidator:
    """Runs every rule of a seasonal topic assignment."""

    rules: list[SeasonalTopicAssignmentRule]

    def validate(self, item: SeasonalTopicAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalTopicAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTopicAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_topic_assignment_validator() -> SeasonalTopicAssignmentValidator:
    return SeasonalTopicAssignmentValidator(
        rules=[SeasonalTopicAssignmentRequiredLabelRule(message="seasonal topic assignment needs this field"), SeasonalTopicAssignmentLabelLengthRule(max_length=86400), SeasonalTopicAssignmentNullRatioRangeRule(min=7.7, max=3532.9), SeasonalTopicAssignmentVersionRangeRule(min=64, max=3600), SeasonalTopicAssignmentRequiredColumnRule(message="seasonal topic assignment needs a value")],
    )


class SeasonalTopicAssignmentStore(Protocol):
    """Keeps seasonal topic assignments by code."""

    def find(self, code: str) -> SeasonalTopicAssignment | None: ...

    def save(self, item: SeasonalTopicAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTopicAssignment]: ...


@dataclass
class MemorySeasonalTopicAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTopicAssignment]
    order: list[str]

    def find(self, code: str) -> SeasonalTopicAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTopicAssignment) -> None:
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

    def list(self) -> list[SeasonalTopicAssignment]:
        out: list[SeasonalTopicAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_topic_assignment_store() -> SeasonalTopicAssignmentStore:
    return MemorySeasonalTopicAssignmentStore(items={}, order=[])


@dataclass
class CachedSeasonalTopicAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTopicAssignmentStore
    entries: dict[str, SeasonalTopicAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTopicAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTopicAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTopicAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTopicAssignment]:
        return self.inner.list()


def new_cached_seasonal_topic_assignment_store(
    inner: MemorySeasonalTopicAssignmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTopicAssignmentStore:
    return CachedSeasonalTopicAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalTopicAssignmentQuery:
    """Selects seasonal topic assignments. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTopicAssignment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTopicAssignment]) -> list[SeasonalTopicAssignment]:
        matched: list[SeasonalTopicAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_topic_assignments(
    store: SeasonalTopicAssignmentStore,
    query: SeasonalTopicAssignmentQuery,
) -> list[SeasonalTopicAssignment]:
    return query.apply(store.list())


class SeasonalTopicAssignmentStep(Protocol):
    """One step of the seasonal topic assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTopicAssignment, value: float) -> float: ...


@dataclass
class TieredSeasonalTopicAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalTopicAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalTopicAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalTopicAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalTopicAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalTopicAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalTopicAssignmentEngine:
    """Runs the seasonal topic assignment steps in order and keeps a trace of each."""

    steps: list[SeasonalTopicAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalTopicAssignment) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[SeasonalTopicAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_topic_assignment_engine() -> SeasonalTopicAssignmentEngine:
    return SeasonalTopicAssignmentEngine(
        steps=[TieredSeasonalTopicAssignmentAdjuster(bounds=[4716.0, 4979.0], rates=[0.89, 1.03]), MinimumSeasonalTopicAssignmentAdjuster(minimum=28.6), CapSeasonalTopicAssignmentAdjuster(cap=26093.0)],
        trace=[],
        floor=0.4,
        ceiling=35646.4,
    )


@dataclass
class SeasonalTopicAssignmentView:
    """How screens and exports show a seasonal topic assignment."""

    code_text: str
    label: str
    segment: str
    column: str
    version: str
    updated_at: str
    null_ratio_text: str
    owner_team_text: str
    status_label: str


def to_seasonal_topic_assignment_view(item: SeasonalTopicAssignment) -> SeasonalTopicAssignmentView:
    return SeasonalTopicAssignmentView(
        code_text=truncate(item.code, 64),
        label=item.label,
        segment=item.segment,
        column=truncate(item.column, 40),
        version=str(item.version),
        updated_at=str(item.updated_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        owner_team_text=truncate(item.owner_team, 64),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_topic_assignment_views(items: list[SeasonalTopicAssignment]) -> list[SeasonalTopicAssignmentView]:
    views: list[SeasonalTopicAssignmentView] = []
    for item in items:
        views.append(to_seasonal_topic_assignment_view(item))
    return views


def sum_seasonal_topic_assignment_view(view: SeasonalTopicAssignmentView) -> float:
    parsed_version = int(view.version)
    parsed_updated_at = int(view.updated_at)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_version) + float(parsed_updated_at) + parsed_null_ratio


@dataclass
class SeasonalTopicAssignmentCoordinator:
    """Moves seasonal topic assignments through their life cycle and keeps a journal of what it did."""

    store: SeasonalTopicAssignmentStore
    validator: SeasonalTopicAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalTopicAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal topic assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalTopicAssignmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal topic assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalTopicAssignmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal topic assignment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_topic_assignment_coordinator(
    store: SeasonalTopicAssignmentStore,
    clock: Clock,
) -> SeasonalTopicAssignmentCoordinator:
    return SeasonalTopicAssignmentCoordinator(
        store=store,
        validator=default_seasonal_topic_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_topic_assignment_engine(),
    )


def seasonal_topic_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_seasonal_topic_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-topic-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_consumer_lag_manifests_for_assignment(items: list[ConsumerLagManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_seasonal_topic_assignments_from_manifest(
    items: list[ConsumerLagManifest],
) -> list[SeasonalTopicAssignment]:
    out: list[SeasonalTopicAssignment] = []
    for item in items:
        derived = new_seasonal_topic_assignment(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_seasonal_topic_assignment(item: SeasonalTopicAssignment) -> str:
    return classify_consumer_lag_plan(item.weighted_load())
