"""Partition plan milestones: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanMilestoneStatus(StrEnum):
    """Where a partition plan milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PartitionPlanMilestone:
    """A partition plan milestone as the partition plan team keeps it."""

    code: str
    title: str
    model_id: str
    category: str
    margin: float
    starts_at: int
    dataset_id: str
    floor_value: float
    status: PartitionPlanMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanMilestoneStatus) -> bool:
        match self.status:
            case PartitionPlanMilestoneStatus.PLANNED:
                match next_:
                    case PartitionPlanMilestoneStatus.IN_PROGRESS:
                        return True
                return False
            case PartitionPlanMilestoneStatus.SCHEDULED:
                return next_ == PartitionPlanMilestoneStatus.CANCELLED
            case PartitionPlanMilestoneStatus.IN_PROGRESS:
                match next_:
                    case PartitionPlanMilestoneStatus.COMPLETED | PartitionPlanMilestoneStatus.CANCELLED:
                        return True
                return False
            case PartitionPlanMilestoneStatus.COMPLETED:
                match next_:
                    case PartitionPlanMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.starts_at) * self.margin, 2)

    def copy(self) -> PartitionPlanMilestone:
        return PartitionPlanMilestone(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            category=self.category,
            margin=self.margin,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_partition_plan_milestone(code: str, title: str) -> PartitionPlanMilestone:
    """Starts a partition plan milestone in status planned."""
    return PartitionPlanMilestone(
        code=code,
        title=title,
        model_id="",
        category="",
        margin=0.0,
        starts_at=0,
        dataset_id="",
        floor_value=0.0,
        status=PartitionPlanMilestoneStatus.PLANNED,
    )


class PartitionPlanMilestoneRule(Protocol):
    """A rule a partition plan milestone must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanMilestone) -> list[str]: ...


@dataclass
class PartitionPlanMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanMilestone) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanMilestoneMarginRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanMilestone) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanMilestoneValidator:
    """Runs every rule of a partition plan milestone."""

    rules: list[PartitionPlanMilestoneRule]

    def validate(self, item: PartitionPlanMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_milestone_validator() -> PartitionPlanMilestoneValidator:
    return PartitionPlanMilestoneValidator(
        rules=[PartitionPlanMilestoneStartsAtRangeRule(min=16, max=255), PartitionPlanMilestoneMarginRangeRule(min=9.1, max=2669.9), PartitionPlanMilestoneTitleLengthRule(max_length=80), PartitionPlanMilestoneCodePrefixRule(prefix="OPS")],
    )


class PartitionPlanMilestoneStore(Protocol):
    """Keeps partition plan milestones by code."""

    def find(self, code: str) -> PartitionPlanMilestone | None: ...

    def save(self, item: PartitionPlanMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanMilestone]: ...


@dataclass
class MemoryPartitionPlanMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanMilestone]
    order: list[str]

    def find(self, code: str) -> PartitionPlanMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanMilestone) -> None:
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

    def list(self) -> list[PartitionPlanMilestone]:
        out: list[PartitionPlanMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_milestone_store() -> PartitionPlanMilestoneStore:
    return MemoryPartitionPlanMilestoneStore(items={}, order=[])


@dataclass
class CachedPartitionPlanMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanMilestoneStore
    entries: dict[str, PartitionPlanMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanMilestone]:
        return self.inner.list()


def new_cached_partition_plan_milestone_store(
    inner: MemoryPartitionPlanMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanMilestoneStore:
    return CachedPartitionPlanMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanMilestoneQuery:
    """Selects partition plan milestones. Empty fields match all."""

    category: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanMilestone) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanMilestone]) -> list[PartitionPlanMilestone]:
        matched: list[PartitionPlanMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_milestones(
    store: PartitionPlanMilestoneStore,
    query: PartitionPlanMilestoneQuery,
) -> list[PartitionPlanMilestone]:
    return query.apply(store.list())


class PartitionPlanMilestoneAdjuster(Protocol):
    """One step of the partition plan milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanMilestone, value: float) -> float: ...


@dataclass
class CategoryPartitionPlanMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PartitionPlanMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPartitionPlanMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPartitionPlanMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPartitionPlanMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PartitionPlanMilestoneEngine:
    """Runs the partition plan milestone steps in order and keeps a trace of each."""

    steps: list[PartitionPlanMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanMilestone) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_milestone_engine() -> PartitionPlanMilestoneEngine:
    return PartitionPlanMilestoneEngine(
        steps=[CategoryPartitionPlanMilestoneAdjuster(factors={"south": 1.11}), TieredPartitionPlanMilestoneAdjuster(bounds=[5354.0, 8188.0], rates=[0.97, 1.2]), RoundingPartitionPlanMilestoneAdjuster(step=0.1), MinimumPartitionPlanMilestoneAdjuster(minimum=25.0)],
        trace=[],
        floor=2.4,
        ceiling=42243.0,
    )


@dataclass
class PartitionPlanMilestoneView:
    """How screens and exports show a partition plan milestone."""

    code: str
    title_text: str
    model_id: str
    category: str
    margin: str
    starts_at_text: str
    dataset_id: str
    floor_value: str
    status_label: str


def to_partition_plan_milestone_view(item: PartitionPlanMilestone) -> PartitionPlanMilestoneView:
    return PartitionPlanMilestoneView(
        code=item.code,
        title_text=truncate(item.title, 80),
        model_id=item.model_id,
        category=item.category,
        margin=format(item.margin, ".2f"),
        starts_at_text=str(item.starts_at),
        dataset_id=item.dataset_id,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_milestone_views(items: list[PartitionPlanMilestone]) -> list[PartitionPlanMilestoneView]:
    views: list[PartitionPlanMilestoneView] = []
    for item in items:
        views.append(to_partition_plan_milestone_view(item))
    return views


def sum_partition_plan_milestone_view(view: PartitionPlanMilestoneView) -> float:
    parsed_margin = float(view.margin)
    parsed_starts_at = int(view.starts_at_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_margin + float(parsed_starts_at) + parsed_floor_value


@dataclass
class PartitionPlanMilestoneReport:
    """Totals of partition plan milestones by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_partition_plan_milestone_report(
    title: str,
    items: list[PartitionPlanMilestone],
    clock: Clock,
) -> PartitionPlanMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def partition_plan_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15020.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15020.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_partition_plan_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_partition_plan_milestone(score: float) -> str:
    """Names the band a partition plan milestone score falls in."""
    if score < 39.3:
        return "medium"
    if score < 73.3:
        return "watch"
    if score < 98.5:
        return "low"
    return "ok"
