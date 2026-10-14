"""Batched retention groups: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedRetentionGroupStatus(StrEnum):
    """Where a batched retention group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedRetentionGroup:
    """A batched retention group as the retention team keeps it."""

    code: str
    name: str
    quantity: int
    duration_minutes: int
    floor_value: float
    active: bool
    dataset_id: str
    budget: float
    locale: str
    ceiling: float
    status: BatchedRetentionGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionGroupStatus) -> bool:
        match self.status:
            case BatchedRetentionGroupStatus.PLANNED:
                return next_ == BatchedRetentionGroupStatus.IN_PROGRESS or next_ == BatchedRetentionGroupStatus.COMPLETED
            case BatchedRetentionGroupStatus.SCHEDULED:
                return next_ == BatchedRetentionGroupStatus.COMPLETED
            case BatchedRetentionGroupStatus.IN_PROGRESS:
                return next_ == BatchedRetentionGroupStatus.COMPLETED or next_ == BatchedRetentionGroupStatus.CANCELLED
            case BatchedRetentionGroupStatus.COMPLETED:
                return next_ == BatchedRetentionGroupStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedRetentionGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(self.ceiling - float(self.duration_minutes), 2)

    def copy(self) -> BatchedRetentionGroup:
        return BatchedRetentionGroup(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            duration_minutes=self.duration_minutes,
            floor_value=self.floor_value,
            active=self.active,
            dataset_id=self.dataset_id,
            budget=self.budget,
            locale=self.locale,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_retention_group(code: str, name: str) -> BatchedRetentionGroup:
    """Starts a batched retention group in status planned."""
    return BatchedRetentionGroup(
        code=code,
        name=name,
        quantity=0,
        duration_minutes=0,
        floor_value=0.0,
        active=False,
        dataset_id="",
        budget=0.0,
        locale="",
        ceiling=0.0,
        status=BatchedRetentionGroupStatus.PLANNED,
    )


class BatchedRetentionGroupRule(Protocol):
    """A rule a batched retention group must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRetentionGroup) -> list[str]: ...


@dataclass
class BatchedRetentionGroupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedRetentionGroup) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRetentionGroupRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedRetentionGroup) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionGroupRequiredCodeRule:
    message: str

    def check(self, item: BatchedRetentionGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionGroupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRetentionGroup) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRetentionGroupValidator:
    """Runs every rule of a batched retention group."""

    rules: list[BatchedRetentionGroupRule]

    def validate(self, item: BatchedRetentionGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedRetentionGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRetentionGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_retention_group_validator() -> BatchedRetentionGroupValidator:
    return BatchedRetentionGroupValidator(
        rules=[BatchedRetentionGroupDurationMinutesRangeRule(min=80, max=1000), BatchedRetentionGroupRequiredDatasetIdRule(message="batched retention group needs this field"), BatchedRetentionGroupRequiredCodeRule(message="batched retention group needs an entry"), BatchedRetentionGroupBudgetRangeRule(min=4.0, max=3977.8)],
    )


class BatchedRetentionGroupStore(Protocol):
    """Keeps batched retention groups by code."""

    def find(self, code: str) -> BatchedRetentionGroup | None: ...

    def save(self, item: BatchedRetentionGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRetentionGroup]: ...


@dataclass
class MemoryBatchedRetentionGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRetentionGroup]
    order: list[str]

    def find(self, code: str) -> BatchedRetentionGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRetentionGroup) -> None:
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

    def list(self) -> list[BatchedRetentionGroup]:
        out: list[BatchedRetentionGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_retention_group_store() -> BatchedRetentionGroupStore:
    return MemoryBatchedRetentionGroupStore(items={}, order=[])


@dataclass
class CachedBatchedRetentionGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRetentionGroupStore
    entries: dict[str, BatchedRetentionGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRetentionGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRetentionGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRetentionGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRetentionGroup]:
        return self.inner.list()


def new_cached_batched_retention_group_store(
    inner: MemoryBatchedRetentionGroupStore,
    ttl: int,
    clock: Clock,
) -> BatchedRetentionGroupStore:
    return CachedBatchedRetentionGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRetentionGroupQuery:
    """Selects batched retention groups. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRetentionGroup) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRetentionGroup]) -> list[BatchedRetentionGroup]:
        matched: list[BatchedRetentionGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_retention_groups(
    store: BatchedRetentionGroupStore,
    query: BatchedRetentionGroupQuery,
) -> list[BatchedRetentionGroup]:
    return query.apply(store.list())


class BatchedRetentionGroupModifier(Protocol):
    """One step of the batched retention group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRetentionGroup, value: float) -> float: ...


@dataclass
class CapBatchedRetentionGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRetentionGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedRetentionGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRetentionGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedRetentionGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedRetentionGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleBatchedRetentionGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: BatchedRetentionGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedRetentionGroupEngine:
    """Runs the batched retention group steps in order and keeps a trace of each."""

    steps: list[BatchedRetentionGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedRetentionGroup) -> float:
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

    def evaluate_all(self, items: list[BatchedRetentionGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_retention_group_engine() -> BatchedRetentionGroupEngine:
    return BatchedRetentionGroupEngine(
        steps=[CapBatchedRetentionGroupAdjuster(cap=3765.0), TieredBatchedRetentionGroupAdjuster(bounds=[6501.0, 7903.0, 8861.0, 9426.0], rates=[0.9, 0.96, 0.89, 0.85]), MinimumBatchedRetentionGroupAdjuster(minimum=37.6), LocaleBatchedRetentionGroupAdjuster(factors={"south": 1.0, "north": 1.2, "west": 1.36})],
        trace=[],
        floor=2.4,
        ceiling=30494.0,
    )


@dataclass
class BatchedRetentionGroupReport:
    """Totals of batched retention groups by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_batched_retention_group_report(
    title: str,
    items: list[BatchedRetentionGroup],
    clock: Clock,
) -> BatchedRetentionGroupReport:
    groups: dict[str, list[BatchedRetentionGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedRetentionGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return BatchedRetentionGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_retention_group_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_batched_retention_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-retention-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_retention_group(score: float) -> str:
    """Names the band a batched retention group score falls in."""
    if score < 94.9:
        return "low"
    if score < 96.6:
        return "ok"
    return "elevated"


def batched_retention_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
