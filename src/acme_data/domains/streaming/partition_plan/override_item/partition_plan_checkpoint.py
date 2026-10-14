"""Partition plan checkpoints: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.draft.pending_consumer_lag_snapshot import PendingConsumerLagSnapshot
from acme_data.domains.streaming.consumer_lag.draft.scheduled_consumer_lag_allocation import (
    normalize_scheduled_consumer_lag_allocation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanCheckpointStatus(StrEnum):
    """Where a partition plan checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PartitionPlanCheckpoint:
    """The record of a partition plan checkpoint and its current status."""

    code: str
    title: str
    model_id: str
    accuracy: float
    attempts: int
    threshold: float
    status: PartitionPlanCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanCheckpointStatus) -> bool:
        match self.status:
            case PartitionPlanCheckpointStatus.DRAFT:
                return next_ == PartitionPlanCheckpointStatus.PENDING or next_ == PartitionPlanCheckpointStatus.SUSPENDED
            case PartitionPlanCheckpointStatus.PENDING:
                match next_:
                    case PartitionPlanCheckpointStatus.SUSPENDED | PartitionPlanCheckpointStatus.CLOSED:
                        return True
                return False
            case PartitionPlanCheckpointStatus.ACTIVE:
                match next_:
                    case PartitionPlanCheckpointStatus.SUSPENDED | PartitionPlanCheckpointStatus.CLOSED:
                        return True
                return False
            case PartitionPlanCheckpointStatus.SUSPENDED:
                match next_:
                    case PartitionPlanCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.attempts) * self.threshold, 2)

    def copy(self) -> PartitionPlanCheckpoint:
        return PartitionPlanCheckpoint(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            accuracy=self.accuracy,
            attempts=self.attempts,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_checkpoint(code: str, title: str) -> PartitionPlanCheckpoint:
    """Starts a partition plan checkpoint in status draft."""
    return PartitionPlanCheckpoint(
        code=code,
        title=title,
        model_id="",
        accuracy=0.0,
        attempts=0,
        threshold=0.0,
        status=PartitionPlanCheckpointStatus.DRAFT,
    )


class PartitionPlanCheckpointRule(Protocol):
    """A rule a partition plan checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanCheckpoint) -> list[str]: ...


@dataclass
class PartitionPlanCheckpointRequiredModelIdRule:
    message: str

    def check(self, item: PartitionPlanCheckpoint) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanCheckpointRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanCheckpointAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanCheckpoint) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanCheckpointValidator:
    """Runs every rule of a partition plan checkpoint."""

    rules: list[PartitionPlanCheckpointRule]

    def validate(self, item: PartitionPlanCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_checkpoint_validator() -> PartitionPlanCheckpointValidator:
    return PartitionPlanCheckpointValidator(
        rules=[PartitionPlanCheckpointRequiredModelIdRule(message="partition plan checkpoint needs this field"), PartitionPlanCheckpointTitleLengthRule(max_length=32), PartitionPlanCheckpointRequiredTitleRule(message="partition plan checkpoint needs a value"), PartitionPlanCheckpointAccuracyRangeRule(min=6.6, max=4178.3)],
    )


class PartitionPlanCheckpointStore(Protocol):
    """Keeps partition plan checkpoints by code."""

    def find(self, code: str) -> PartitionPlanCheckpoint | None: ...

    def save(self, item: PartitionPlanCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanCheckpoint]: ...


@dataclass
class MemoryPartitionPlanCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanCheckpoint]
    order: list[str]

    def find(self, code: str) -> PartitionPlanCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanCheckpoint) -> None:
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

    def list(self) -> list[PartitionPlanCheckpoint]:
        out: list[PartitionPlanCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_checkpoint_store() -> PartitionPlanCheckpointStore:
    return MemoryPartitionPlanCheckpointStore(items={}, order=[])


@dataclass
class CachedPartitionPlanCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanCheckpointStore
    entries: dict[str, PartitionPlanCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanCheckpoint]:
        return self.inner.list()


def new_cached_partition_plan_checkpoint_store(
    inner: MemoryPartitionPlanCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanCheckpointStore:
    return CachedPartitionPlanCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanCheckpointQuery:
    """Selects partition plan checkpoints. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanCheckpoint]) -> list[PartitionPlanCheckpoint]:
        matched: list[PartitionPlanCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_checkpoints(
    store: PartitionPlanCheckpointStore,
    query: PartitionPlanCheckpointQuery,
) -> list[PartitionPlanCheckpoint]:
    return query.apply(store.list())


class PartitionPlanCheckpointFactor(Protocol):
    """One step of the partition plan checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanCheckpoint, value: float) -> float: ...


@dataclass
class MinimumPartitionPlanCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPartitionPlanCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPartitionPlanCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPartitionPlanCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPartitionPlanCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPartitionPlanCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PartitionPlanCheckpointEngine:
    """Runs the partition plan checkpoint steps in order and keeps a trace of each."""

    steps: list[PartitionPlanCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PartitionPlanCheckpoint) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_partition_plan_checkpoint_engine(flags: Registry) -> PartitionPlanCheckpointEngine:
    return PartitionPlanCheckpointEngine(
        steps=[MinimumPartitionPlanCheckpointAdjuster(minimum=24.3), PercentPartitionPlanCheckpointAdjuster(percent=21.4), CapPartitionPlanCheckpointAdjuster(cap=11881.0), RoundingPartitionPlanCheckpointAdjuster(step=0.05), FlaggedPartitionPlanCheckpointAdjuster(flags=flags, flag="partition-plan-checkpoint-scheduled", percent=-9.2), TieredPartitionPlanCheckpointAdjuster(bounds=[2835.0, 5724.0, 8957.0], rates=[0.95, 0.85, 1.0])],
        trace=[],
        floor=3.6,
        ceiling=56695.9,
    )


@dataclass
class PartitionPlanCheckpointView:
    """How screens and exports show a partition plan checkpoint."""

    code_text: str
    title: str
    model_id_text: str
    accuracy_text: str
    attempts: str
    threshold: str
    status_label: str


def to_partition_plan_checkpoint_view(item: PartitionPlanCheckpoint) -> PartitionPlanCheckpointView:
    return PartitionPlanCheckpointView(
        code_text=item.code,
        title=truncate(item.title, 64),
        model_id_text=item.model_id,
        accuracy_text=format(item.accuracy, ".2f"),
        attempts=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_checkpoint_views(items: list[PartitionPlanCheckpoint]) -> list[PartitionPlanCheckpointView]:
    views: list[PartitionPlanCheckpointView] = []
    for item in items:
        views.append(to_partition_plan_checkpoint_view(item))
    return views


def sum_partition_plan_checkpoint_view(view: PartitionPlanCheckpointView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_attempts = int(view.attempts)
    parsed_threshold = float(view.threshold)
    return parsed_accuracy + float(parsed_attempts) + parsed_threshold


@dataclass
class PartitionPlanCheckpointReport:
    """Totals of partition plan checkpoints by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_partition_plan_checkpoint_report(
    title: str,
    items: list[PartitionPlanCheckpoint],
    clock: Clock,
) -> PartitionPlanCheckpointReport:
    groups: dict[str, list[PartitionPlanCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return PartitionPlanCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def partition_plan_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63065.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63065.0:
            break
        spent += amount
        accepted += 1
    return accepted


def partition_plan_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def partition_plan_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_partition_plan_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_consumer_lag_snapshots_for_checkpoint(
    items: list[PendingConsumerLagSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_partition_plan_checkpoints_from_snapshot(
    items: list[PendingConsumerLagSnapshot],
) -> list[PartitionPlanCheckpoint]:
    out: list[PartitionPlanCheckpoint] = []
    for item in items:
        derived = new_partition_plan_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_partition_plan_checkpoint(item: PartitionPlanCheckpoint) -> str:
    return normalize_scheduled_consumer_lag_allocation_code(item.code)
