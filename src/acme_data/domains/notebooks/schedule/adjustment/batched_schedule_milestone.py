"""Batched schedule milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedScheduleMilestoneStatus(StrEnum):
    """Where a batched schedule milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedScheduleMilestone:
    """A batched schedule milestone as the schedule team keeps it."""

    code: str
    name: str
    duration_minutes: int
    region: str
    retries: int
    created_at: int
    freshness_hours: int
    capacity: int
    partition: str
    budget: float
    status: BatchedScheduleMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedScheduleMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedScheduleMilestoneStatus) -> bool:
        match self.status:
            case BatchedScheduleMilestoneStatus.CREATED:
                match next_:
                    case BatchedScheduleMilestoneStatus.PUBLISHED | BatchedScheduleMilestoneStatus.RETIRED:
                        return True
                return False
            case BatchedScheduleMilestoneStatus.VALIDATED:
                match next_:
                    case BatchedScheduleMilestoneStatus.PUBLISHED:
                        return True
                return False
            case BatchedScheduleMilestoneStatus.PUBLISHED:
                match next_:
                    case BatchedScheduleMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedScheduleMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schedule milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.retries) + self.budget, 2)

    def copy(self) -> BatchedScheduleMilestone:
        return BatchedScheduleMilestone(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            region=self.region,
            retries=self.retries,
            created_at=self.created_at,
            freshness_hours=self.freshness_hours,
            capacity=self.capacity,
            partition=self.partition,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_schedule_milestone(code: str, name: str) -> BatchedScheduleMilestone:
    """Starts a batched schedule milestone in status created."""
    return BatchedScheduleMilestone(
        code=code,
        name=name,
        duration_minutes=0,
        region="",
        retries=0,
        created_at=0,
        freshness_hours=0,
        capacity=0,
        partition="",
        budget=0.0,
        status=BatchedScheduleMilestoneStatus.CREATED,
    )


class BatchedScheduleMilestoneRule(Protocol):
    """A rule a batched schedule milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedScheduleMilestone) -> list[str]: ...


@dataclass
class BatchedScheduleMilestoneRegionLengthRule:
    max_length: int

    def check(self, item: BatchedScheduleMilestone) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedScheduleMilestoneCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedScheduleMilestone) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class BatchedScheduleMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedScheduleMilestone) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedScheduleMilestoneValidator:
    """Runs every rule of a batched schedule milestone."""

    rules: list[BatchedScheduleMilestoneRule]

    def validate(self, item: BatchedScheduleMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedScheduleMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedScheduleMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schedule_milestone_validator() -> BatchedScheduleMilestoneValidator:
    return BatchedScheduleMilestoneValidator(
        rules=[BatchedScheduleMilestoneRegionLengthRule(max_length=86400), BatchedScheduleMilestoneCreatedAtRangeRule(min=16, max=86400), BatchedScheduleMilestoneRetriesRangeRule(min=16, max=1000)],
    )


class BatchedScheduleMilestoneStore(Protocol):
    """Keeps batched schedule milestones by code."""

    def find(self, code: str) -> BatchedScheduleMilestone | None: ...

    def save(self, item: BatchedScheduleMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedScheduleMilestone]: ...


@dataclass
class MemoryBatchedScheduleMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedScheduleMilestone]
    order: list[str]

    def find(self, code: str) -> BatchedScheduleMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedScheduleMilestone) -> None:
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

    def list(self) -> list[BatchedScheduleMilestone]:
        out: list[BatchedScheduleMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_schedule_milestone_store() -> BatchedScheduleMilestoneStore:
    return MemoryBatchedScheduleMilestoneStore(items={}, order=[])


@dataclass
class CachedBatchedScheduleMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedScheduleMilestoneStore
    entries: dict[str, BatchedScheduleMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedScheduleMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedScheduleMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedScheduleMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedScheduleMilestone]:
        return self.inner.list()


def new_cached_batched_schedule_milestone_store(
    inner: MemoryBatchedScheduleMilestoneStore,
    ttl: int,
    clock: Clock,
) -> BatchedScheduleMilestoneStore:
    return CachedBatchedScheduleMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedScheduleMilestoneQuery:
    """Selects batched schedule milestones. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedScheduleMilestone) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedScheduleMilestone]) -> list[BatchedScheduleMilestone]:
        matched: list[BatchedScheduleMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_schedule_milestones(
    store: BatchedScheduleMilestoneStore,
    query: BatchedScheduleMilestoneQuery,
) -> list[BatchedScheduleMilestone]:
    return query.apply(store.list())


class BatchedScheduleMilestoneModifier(Protocol):
    """One step of the batched schedule milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedScheduleMilestone, value: float) -> float: ...


@dataclass
class RoundingBatchedScheduleMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedScheduleMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedScheduleMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedScheduleMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedScheduleMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedScheduleMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedScheduleMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedScheduleMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionBatchedScheduleMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: BatchedScheduleMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedScheduleMilestoneCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: BatchedScheduleMilestone, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class BatchedScheduleMilestoneEngine:
    """Runs the batched schedule milestone steps in order and keeps a trace of each."""

    steps: list[BatchedScheduleMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedScheduleMilestone) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedScheduleMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_schedule_milestone_engine() -> BatchedScheduleMilestoneEngine:
    return BatchedScheduleMilestoneEngine(
        steps=[RoundingBatchedScheduleMilestoneAdjuster(step=5.0), PercentBatchedScheduleMilestoneAdjuster(percent=-6.5), MinimumBatchedScheduleMilestoneAdjuster(minimum=9.4), TieredBatchedScheduleMilestoneAdjuster(bounds=[3023.0, 5011.0, 7577.0, 8903.0], rates=[1.19, 0.81, 1.02, 1.11]), RegionBatchedScheduleMilestoneAdjuster(factors={"north": 1.22, "online": 1.2}), BatchedScheduleMilestoneCreatedAtOffsetAdjuster(weight=0.84)],
        trace=[],
        floor=1.7,
        ceiling=5308.9,
    )


@dataclass
class BatchedScheduleMilestoneReport:
    """Totals of batched schedule milestones by region."""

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


def build_batched_schedule_milestone_report(
    title: str,
    items: list[BatchedScheduleMilestone],
    clock: Clock,
) -> BatchedScheduleMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedScheduleMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedScheduleMilestoneWorkflow:
    """Moves batched schedule milestones through their life cycle and keeps a journal of what it did."""

    store: BatchedScheduleMilestoneStore
    validator: BatchedScheduleMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: BatchedScheduleMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schedule milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedScheduleMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schedule milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedScheduleMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schedule milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_batched_schedule_milestone_workflow(
    store: BatchedScheduleMilestoneStore,
    clock: Clock,
) -> BatchedScheduleMilestoneWorkflow:
    return BatchedScheduleMilestoneWorkflow(
        store=store,
        validator=default_batched_schedule_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_schedule_milestone_engine(),
    )


def normalize_batched_schedule_milestone_code(code: str) -> str:
    """Puts a batched schedule milestone code in its canonical BSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSM-"):
        return clean
    return f"BSM-{clean.replace(' ', '-')}"


def classify_batched_schedule_milestone(score: float) -> str:
    """Names the band a batched schedule milestone score falls in."""
    if score < 31.2:
        return "high"
    if score < 64.4:
        return "minimal"
    return "ok"


def batched_schedule_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83886.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83886.0:
            break
        spent += amount
        accepted += 1
    return accepted
