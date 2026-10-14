"""Schedule rollups: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.review.export_review import ExportReview, classify_export_review
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleRollupStatus(StrEnum):
    """Where a schedule rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduleRollup:
    """A schedule rollup. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    capacity: int
    category: str
    version: int
    freshness_hours: int
    created_at: int
    summary: str
    schema_version: int
    sequence: int
    status: ScheduleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduleRollupStatus) -> bool:
        match self.status:
            case ScheduleRollupStatus.PLANNED:
                match next_:
                    case ScheduleRollupStatus.COMPLETED:
                        return True
                return False
            case ScheduleRollupStatus.SCHEDULED:
                return next_ == ScheduleRollupStatus.COMPLETED
            case ScheduleRollupStatus.IN_PROGRESS:
                return next_ == ScheduleRollupStatus.CANCELLED
            case ScheduleRollupStatus.COMPLETED:
                return next_ == ScheduleRollupStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(self.drift * float(self.schema_version), 2)

    def copy(self) -> ScheduleRollup:
        return ScheduleRollup(
            code=self.code,
            label=self.label,
            drift=self.drift,
            capacity=self.capacity,
            category=self.category,
            version=self.version,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            summary=self.summary,
            schema_version=self.schema_version,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_schedule_rollup(code: str, label: str) -> ScheduleRollup:
    """Starts a schedule rollup in status planned."""
    return ScheduleRollup(
        code=code,
        label=label,
        drift=0.0,
        capacity=0,
        category="",
        version=0,
        freshness_hours=0,
        created_at=0,
        summary="",
        schema_version=0,
        sequence=0,
        status=ScheduleRollupStatus.PLANNED,
    )


class ScheduleRollupRule(Protocol):
    """A rule a schedule rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleRollup) -> list[str]: ...


@dataclass
class ScheduleRollupCategoryLengthRule:
    max_length: int

    def check(self, item: ScheduleRollup) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleRollupVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleRollup) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ScheduleRollupRequiredCategoryRule:
    message: str

    def check(self, item: ScheduleRollup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleRollupValidator:
    """Runs every rule of a schedule rollup."""

    rules: list[ScheduleRollupRule]

    def validate(self, item: ScheduleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_rollup_validator() -> ScheduleRollupValidator:
    return ScheduleRollupValidator(
        rules=[ScheduleRollupCategoryLengthRule(max_length=64), ScheduleRollupVersionRangeRule(min=3600, max=86400), ScheduleRollupRequiredCategoryRule(message="schedule rollup needs an entry")],
    )


class ScheduleRollupStore(Protocol):
    """Keeps schedule rollups by code."""

    def find(self, code: str) -> ScheduleRollup | None: ...

    def save(self, item: ScheduleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleRollup]: ...


@dataclass
class MemoryScheduleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleRollup]
    order: list[str]

    def find(self, code: str) -> ScheduleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleRollup) -> None:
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

    def list(self) -> list[ScheduleRollup]:
        out: list[ScheduleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_rollup_store() -> ScheduleRollupStore:
    return MemoryScheduleRollupStore(items={}, order=[])


@dataclass
class CachedScheduleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleRollupStore
    entries: dict[str, ScheduleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleRollup]:
        return self.inner.list()


def new_cached_schedule_rollup_store(
    inner: MemoryScheduleRollupStore,
    ttl: int,
    clock: Clock,
) -> ScheduleRollupStore:
    return CachedScheduleRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleRollupQuery:
    """Selects schedule rollups. Empty fields match all."""

    category: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleRollup]) -> list[ScheduleRollup]:
        matched: list[ScheduleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_rollups(store: ScheduleRollupStore, query: ScheduleRollupQuery) -> list[ScheduleRollup]:
    return query.apply(store.list())


class ScheduleRollupModifier(Protocol):
    """One step of the schedule rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleRollup, value: float) -> float: ...


@dataclass
class CategoryScheduleRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ScheduleRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduleRollupDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ScheduleRollup, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapScheduleRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleRollupEngine:
    """Runs the schedule rollup steps in order and keeps a trace of each."""

    steps: list[ScheduleRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduleRollup) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ScheduleRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schedule_rollup_engine() -> ScheduleRollupEngine:
    return ScheduleRollupEngine(
        steps=[CategoryScheduleRollupAdjuster(factors={"north": 1.01}), ScheduleRollupDriftOffsetAdjuster(weight=1.98), CapScheduleRollupAdjuster(cap=42539.0)],
        trace=[],
        floor=3.9,
        ceiling=21991.4,
    )


def classify_schedule_rollup(score: float) -> str:
    """Names the band a schedule rollup score falls in."""
    if score < 5.6:
        return "elevated"
    if score < 62.3:
        return "watch"
    return "critical"


def schedule_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_schedule_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_export_reviews_for_rollup(items: list[ExportReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_schedule_rollups_from_review(items: list[ExportReview]) -> list[ScheduleRollup]:
    out: list[ScheduleRollup] = []
    for item in items:
        derived = new_schedule_rollup(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_schedule_rollup(item: ScheduleRollup) -> str:
    return classify_export_review(item.projected_total())
