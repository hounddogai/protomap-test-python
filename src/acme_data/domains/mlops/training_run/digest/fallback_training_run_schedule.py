"""Fallback training run schedules: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTrainingRunScheduleStatus(StrEnum):
    """Where a fallback training run schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackTrainingRunSchedule:
    """One fallback training run schedule, with what the planners need to act on it."""

    code: str
    name: str
    updated_at: int
    dataset_id: str
    ceiling: float
    region: str
    freshness_hours: int
    active: bool
    threshold: float
    created_at: int
    notes: str
    status: FallbackTrainingRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTrainingRunScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackTrainingRunScheduleStatus) -> bool:
        match self.status:
            case FallbackTrainingRunScheduleStatus.CREATED:
                match next_:
                    case FallbackTrainingRunScheduleStatus.RETIRED:
                        return True
                return False
            case FallbackTrainingRunScheduleStatus.VALIDATED:
                match next_:
                    case FallbackTrainingRunScheduleStatus.PUBLISHED | FallbackTrainingRunScheduleStatus.RETIRED:
                        return True
                return False
            case FallbackTrainingRunScheduleStatus.PUBLISHED:
                match next_:
                    case FallbackTrainingRunScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackTrainingRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback training run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(float(self.created_at) - float(self.updated_at), 2)

    def copy(self) -> FallbackTrainingRunSchedule:
        return FallbackTrainingRunSchedule(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            region=self.region,
            freshness_hours=self.freshness_hours,
            active=self.active,
            threshold=self.threshold,
            created_at=self.created_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_training_run_schedule(code: str, name: str) -> FallbackTrainingRunSchedule:
    """Starts a fallback training run schedule in status created."""
    return FallbackTrainingRunSchedule(
        code=code,
        name=name,
        updated_at=0,
        dataset_id="",
        ceiling=0.0,
        region="",
        freshness_hours=0,
        active=False,
        threshold=0.0,
        created_at=0,
        notes="",
        status=FallbackTrainingRunScheduleStatus.CREATED,
    )


class FallbackTrainingRunScheduleRule(Protocol):
    """A rule a fallback training run schedule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackTrainingRunSchedule) -> list[str]: ...


@dataclass
class FallbackTrainingRunScheduleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackTrainingRunSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackTrainingRunScheduleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackTrainingRunSchedule) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackTrainingRunScheduleRequiredRegionRule:
    message: str

    def check(self, item: FallbackTrainingRunSchedule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTrainingRunScheduleRequiredDatasetIdRule:
    message: str

    def check(self, item: FallbackTrainingRunSchedule) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTrainingRunScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: FallbackTrainingRunSchedule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackTrainingRunScheduleValidator:
    """Runs every rule of a fallback training run schedule."""

    rules: list[FallbackTrainingRunScheduleRule]

    def validate(self, item: FallbackTrainingRunSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackTrainingRunSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackTrainingRunSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_training_run_schedule_validator() -> FallbackTrainingRunScheduleValidator:
    return FallbackTrainingRunScheduleValidator(
        rules=[FallbackTrainingRunScheduleCodePrefixRule(prefix="OPS"), FallbackTrainingRunScheduleUpdatedAtRangeRule(min=16, max=120), FallbackTrainingRunScheduleRequiredRegionRule(message="fallback training run schedule needs a value"), FallbackTrainingRunScheduleRequiredDatasetIdRule(message="fallback training run schedule needs a value"), FallbackTrainingRunScheduleFreshnessHoursRangeRule(min=16, max=80)],
    )


class FallbackTrainingRunScheduleStore(Protocol):
    """Keeps fallback training run schedules by code."""

    def find(self, code: str) -> FallbackTrainingRunSchedule | None: ...

    def save(self, item: FallbackTrainingRunSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackTrainingRunSchedule]: ...


@dataclass
class MemoryFallbackTrainingRunScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackTrainingRunSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackTrainingRunSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackTrainingRunSchedule) -> None:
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

    def list(self) -> list[FallbackTrainingRunSchedule]:
        out: list[FallbackTrainingRunSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_training_run_schedule_store() -> FallbackTrainingRunScheduleStore:
    return MemoryFallbackTrainingRunScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackTrainingRunScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackTrainingRunScheduleStore
    entries: dict[str, FallbackTrainingRunSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackTrainingRunSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackTrainingRunSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackTrainingRunSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackTrainingRunSchedule]:
        return self.inner.list()


def new_cached_fallback_training_run_schedule_store(
    inner: MemoryFallbackTrainingRunScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackTrainingRunScheduleStore:
    return CachedFallbackTrainingRunScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackTrainingRunScheduleQuery:
    """Selects fallback training run schedules. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackTrainingRunSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackTrainingRunSchedule]) -> list[FallbackTrainingRunSchedule]:
        matched: list[FallbackTrainingRunSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_training_run_schedules(
    store: FallbackTrainingRunScheduleStore,
    query: FallbackTrainingRunScheduleQuery,
) -> list[FallbackTrainingRunSchedule]:
    return query.apply(store.list())


class FallbackTrainingRunScheduleAdjuster(Protocol):
    """One step of the fallback training run schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackTrainingRunSchedule, value: float) -> float: ...


@dataclass
class FlaggedFallbackTrainingRunScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackTrainingRunSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackTrainingRunScheduleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: FallbackTrainingRunSchedule, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentFallbackTrainingRunScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackTrainingRunSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionFallbackTrainingRunScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: FallbackTrainingRunSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackTrainingRunScheduleEngine:
    """Runs the fallback training run schedule steps in order and keeps a trace of each."""

    steps: list[FallbackTrainingRunScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackTrainingRunSchedule) -> float:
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

    def evaluate_all(self, items: list[FallbackTrainingRunSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_training_run_schedule_engine(flags: Registry) -> FallbackTrainingRunScheduleEngine:
    return FallbackTrainingRunScheduleEngine(
        steps=[FlaggedFallbackTrainingRunScheduleAdjuster(flags=flags, flag="fallback-training-run-schedule-seasonal", percent=1.4), FallbackTrainingRunScheduleFreshnessHoursOffsetAdjuster(weight=1.02), PercentFallbackTrainingRunScheduleAdjuster(percent=-14.9), RegionFallbackTrainingRunScheduleAdjuster(factors={"west": 0.92, "east": 1.07, "central": 0.77})],
        trace=[],
        floor=1.2,
        ceiling=74601.1,
    )


@dataclass
class FallbackTrainingRunScheduleReport:
    """Totals of fallback training run schedules by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_fallback_training_run_schedule_report(
    title: str,
    items: list[FallbackTrainingRunSchedule],
    clock: Clock,
) -> FallbackTrainingRunScheduleReport:
    groups: dict[str, list[FallbackTrainingRunSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackTrainingRunSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return FallbackTrainingRunScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_fallback_training_run_schedule(score: float) -> str:
    """Names the band a fallback training run schedule score falls in."""
    if score < 9.6:
        return "elevated"
    if score < 20.2:
        return "ok"
    if score < 44.8:
        return "watch"
    if score < 60.1:
        return "low"
    return "minimal"


def probe_fallback_training_run_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-training-run-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_fallback_training_run_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_training_run_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23015.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23015.0:
            break
        spent += amount
        accepted += 1
    return accepted
