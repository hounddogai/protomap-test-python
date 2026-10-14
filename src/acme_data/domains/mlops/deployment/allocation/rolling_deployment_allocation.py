"""Rolling deployment allocations: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.entry.default_evaluation_summary import DefaultEvaluationSummary
from acme_data.domains.mlops.evaluation.entry.scheduled_evaluation_entry import scheduled_evaluation_entry_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingDeploymentAllocationStatus(StrEnum):
    """Where a rolling deployment allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingDeploymentAllocation:
    """One rolling deployment allocation, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    currency: str
    sequence: int
    source: str
    duration_minutes: int
    label: str
    starts_at: int
    description: str
    notes: str
    status: RollingDeploymentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeploymentAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingDeploymentAllocationStatus) -> bool:
        match self.status:
            case RollingDeploymentAllocationStatus.IDLE:
                return next_ == RollingDeploymentAllocationStatus.DRAINING or next_ == RollingDeploymentAllocationStatus.STOPPED
            case RollingDeploymentAllocationStatus.WARMING:
                return next_ == RollingDeploymentAllocationStatus.READY or next_ == RollingDeploymentAllocationStatus.DRAINING
            case RollingDeploymentAllocationStatus.READY:
                return next_ == RollingDeploymentAllocationStatus.DRAINING or next_ == RollingDeploymentAllocationStatus.STOPPED
            case RollingDeploymentAllocationStatus.DRAINING:
                return next_ == RollingDeploymentAllocationStatus.STOPPED
        return False

    def move_to(self, next_: RollingDeploymentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling deployment allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.starts_at) + float(self.sequence), 2)

    def copy(self) -> RollingDeploymentAllocation:
        return RollingDeploymentAllocation(
            code=self.code,
            title=self.title,
            partition=self.partition,
            currency=self.currency,
            sequence=self.sequence,
            source=self.source,
            duration_minutes=self.duration_minutes,
            label=self.label,
            starts_at=self.starts_at,
            description=self.description,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_deployment_allocation(code: str, title: str) -> RollingDeploymentAllocation:
    """Starts a rolling deployment allocation in status idle."""
    return RollingDeploymentAllocation(
        code=code,
        title=title,
        partition="",
        currency="",
        sequence=0,
        source="",
        duration_minutes=0,
        label="",
        starts_at=0,
        description="",
        notes="",
        status=RollingDeploymentAllocationStatus.IDLE,
    )


class RollingDeploymentAllocationRule(Protocol):
    """A rule a rolling deployment allocation must pass. Check returns its problems, or none."""

    def check(self, item: RollingDeploymentAllocation) -> list[str]: ...


@dataclass
class RollingDeploymentAllocationRequiredCodeRule:
    message: str

    def check(self, item: RollingDeploymentAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDeploymentAllocationPartitionLengthRule:
    max_length: int

    def check(self, item: RollingDeploymentAllocation) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeploymentAllocationRequiredTitleRule:
    message: str

    def check(self, item: RollingDeploymentAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDeploymentAllocationCodePrefixRule:
    prefix: str

    def check(self, item: RollingDeploymentAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingDeploymentAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingDeploymentAllocation) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDeploymentAllocationCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingDeploymentAllocation) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeploymentAllocationValidator:
    """Runs every rule of a rolling deployment allocation."""

    rules: list[RollingDeploymentAllocationRule]

    def validate(self, item: RollingDeploymentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDeploymentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDeploymentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_deployment_allocation_validator() -> RollingDeploymentAllocationValidator:
    return RollingDeploymentAllocationValidator(
        rules=[RollingDeploymentAllocationRequiredCodeRule(message="rolling deployment allocation needs a value"), RollingDeploymentAllocationPartitionLengthRule(max_length=3600), RollingDeploymentAllocationRequiredTitleRule(message="rolling deployment allocation needs this field"), RollingDeploymentAllocationCodePrefixRule(prefix="X"), RollingDeploymentAllocationStartsAtRangeRule(min=16, max=64), RollingDeploymentAllocationCurrencyLengthRule(max_length=120)],
    )


class RollingDeploymentAllocationStore(Protocol):
    """Keeps rolling deployment allocations by code."""

    def find(self, code: str) -> RollingDeploymentAllocation | None: ...

    def save(self, item: RollingDeploymentAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDeploymentAllocation]: ...


@dataclass
class MemoryRollingDeploymentAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDeploymentAllocation]
    order: list[str]

    def find(self, code: str) -> RollingDeploymentAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDeploymentAllocation) -> None:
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

    def list(self) -> list[RollingDeploymentAllocation]:
        out: list[RollingDeploymentAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_deployment_allocation_store() -> RollingDeploymentAllocationStore:
    return MemoryRollingDeploymentAllocationStore(items={}, order=[])


@dataclass
class CachedRollingDeploymentAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDeploymentAllocationStore
    entries: dict[str, RollingDeploymentAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDeploymentAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDeploymentAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDeploymentAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDeploymentAllocation]:
        return self.inner.list()


def new_cached_rolling_deployment_allocation_store(
    inner: MemoryRollingDeploymentAllocationStore,
    ttl: int,
    clock: Clock,
) -> RollingDeploymentAllocationStore:
    return CachedRollingDeploymentAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDeploymentAllocationQuery:
    """Selects rolling deployment allocations. Empty fields match all."""

    source: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDeploymentAllocation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDeploymentAllocation]) -> list[RollingDeploymentAllocation]:
        matched: list[RollingDeploymentAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_deployment_allocations(
    store: RollingDeploymentAllocationStore,
    query: RollingDeploymentAllocationQuery,
) -> list[RollingDeploymentAllocation]:
    return query.apply(store.list())


class RollingDeploymentAllocationModifier(Protocol):
    """One step of the rolling deployment allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDeploymentAllocation, value: float) -> float: ...


@dataclass
class RollingDeploymentAllocationDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: RollingDeploymentAllocation, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class PercentRollingDeploymentAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDeploymentAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingDeploymentAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDeploymentAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingDeploymentAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDeploymentAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingDeploymentAllocationEngine:
    """Runs the rolling deployment allocation steps in order and keeps a trace of each."""

    steps: list[RollingDeploymentAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDeploymentAllocation) -> float:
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

    def evaluate_all(self, items: list[RollingDeploymentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_deployment_allocation_engine() -> RollingDeploymentAllocationEngine:
    return RollingDeploymentAllocationEngine(
        steps=[RollingDeploymentAllocationDurationMinutesOffsetAdjuster(weight=1.51), PercentRollingDeploymentAllocationAdjuster(percent=9.6), MinimumRollingDeploymentAllocationAdjuster(minimum=38.2), RoundingRollingDeploymentAllocationAdjuster(step=0.25)],
        trace=[],
        floor=1.3,
        ceiling=72134.9,
    )


@dataclass
class RollingDeploymentAllocationView:
    """How screens and exports show a rolling deployment allocation."""

    code: str
    title: str
    partition: str
    currency: str
    sequence: str
    source_text: str
    duration_minutes: str
    label: str
    starts_at: str
    description_text: str
    notes: str
    status_label: str


def to_rolling_deployment_allocation_view(item: RollingDeploymentAllocation) -> RollingDeploymentAllocationView:
    return RollingDeploymentAllocationView(
        code=truncate(item.code, 120),
        title=item.title,
        partition=item.partition,
        currency=item.currency,
        sequence=str(item.sequence),
        source_text=item.source,
        duration_minutes=str(item.duration_minutes),
        label=item.label,
        starts_at=str(item.starts_at),
        description_text=item.description,
        notes=truncate(item.notes, 40),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_deployment_allocation_views(
    items: list[RollingDeploymentAllocation],
) -> list[RollingDeploymentAllocationView]:
    views: list[RollingDeploymentAllocationView] = []
    for item in items:
        views.append(to_rolling_deployment_allocation_view(item))
    return views


def sum_rolling_deployment_allocation_view(view: RollingDeploymentAllocationView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_sequence) + float(parsed_duration_minutes) + float(parsed_starts_at)


@dataclass
class RollingDeploymentAllocationReport:
    """Totals of rolling deployment allocations by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_rolling_deployment_allocation_report(
    title: str,
    items: list[RollingDeploymentAllocation],
    clock: Clock,
) -> RollingDeploymentAllocationReport:
    groups: dict[str, list[RollingDeploymentAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingDeploymentAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return RollingDeploymentAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_deployment_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_deployment_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-deployment-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rolling_deployment_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_evaluation_summaries_for_allocation(
    items: list[DefaultEvaluationSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_rolling_deployment_allocations_from_summary(
    items: list[DefaultEvaluationSummary],
) -> list[RollingDeploymentAllocation]:
    out: list[RollingDeploymentAllocation] = []
    for item in items:
        derived = new_rolling_deployment_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_rolling_deployment_allocation(item: RollingDeploymentAllocation) -> float:
    return scheduled_evaluation_entry_weight(8, True)
