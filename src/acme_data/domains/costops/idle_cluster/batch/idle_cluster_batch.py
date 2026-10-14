"""Idle cluster batches: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.assignment.query_cost_assignment import (
    QueryCostAssignment,
    query_cost_assignment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterBatchStatus(StrEnum):
    """Where a idle cluster batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IdleClusterBatch:
    """The record of a idle cluster batch and its current status."""

    code: str
    name: str
    category: str
    external_ref: str
    model_id: str
    duration_minutes: int
    accuracy: float
    status: IdleClusterBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterBatchStatus) -> bool:
        match self.status:
            case IdleClusterBatchStatus.PLANNED:
                match next_:
                    case IdleClusterBatchStatus.CANCELLED:
                        return True
                return False
            case IdleClusterBatchStatus.SCHEDULED:
                match next_:
                    case IdleClusterBatchStatus.IN_PROGRESS:
                        return True
                return False
            case IdleClusterBatchStatus.IN_PROGRESS:
                match next_:
                    case IdleClusterBatchStatus.COMPLETED | IdleClusterBatchStatus.CANCELLED:
                        return True
                return False
            case IdleClusterBatchStatus.COMPLETED:
                return next_ == IdleClusterBatchStatus.CANCELLED
        return False

    def move_to(self, next_: IdleClusterBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'idle cluster batch'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.duration_minutes) + self.accuracy, 2)

    def copy(self) -> IdleClusterBatch:
        return IdleClusterBatch(
            code=self.code,
            name=self.name,
            category=self.category,
            external_ref=self.external_ref,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_idle_cluster_batch(code: str, name: str) -> IdleClusterBatch:
    """Starts a idle cluster batch in status planned."""
    return IdleClusterBatch(
        code=code,
        name=name,
        category="",
        external_ref="",
        model_id="",
        duration_minutes=0,
        accuracy=0.0,
        status=IdleClusterBatchStatus.PLANNED,
    )


class IdleClusterBatchRule(Protocol):
    """A rule a idle cluster batch must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterBatch) -> list[str]: ...


@dataclass
class IdleClusterBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: IdleClusterBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class IdleClusterBatchCategoryLengthRule:
    max_length: int

    def check(self, item: IdleClusterBatch) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterBatchAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterBatch) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterBatchCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterBatchRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterBatchNameLengthRule:
    max_length: int

    def check(self, item: IdleClusterBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterBatchValidator:
    """Runs every rule of a idle cluster batch."""

    rules: list[IdleClusterBatchRule]

    def validate(self, item: IdleClusterBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_batch_validator() -> IdleClusterBatchValidator:
    return IdleClusterBatchValidator(
        rules=[IdleClusterBatchAllowedCodeRule(allowed=[]), IdleClusterBatchCategoryLengthRule(max_length=64), IdleClusterBatchAccuracyRangeRule(min=3.4, max=992.9), IdleClusterBatchCodePrefixRule(prefix="Q"), IdleClusterBatchRequiredCodeRule(message="idle cluster batch needs a value"), IdleClusterBatchNameLengthRule(max_length=64)],
    )


class IdleClusterBatchStore(Protocol):
    """Keeps idle cluster batches by code."""

    def find(self, code: str) -> IdleClusterBatch | None: ...

    def save(self, item: IdleClusterBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterBatch]: ...


@dataclass
class MemoryIdleClusterBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterBatch]
    order: list[str]

    def find(self, code: str) -> IdleClusterBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterBatch) -> None:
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

    def list(self) -> list[IdleClusterBatch]:
        out: list[IdleClusterBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_batch_store() -> IdleClusterBatchStore:
    return MemoryIdleClusterBatchStore(items={}, order=[])


@dataclass
class CachedIdleClusterBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterBatchStore
    entries: dict[str, IdleClusterBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterBatch]:
        return self.inner.list()


def new_cached_idle_cluster_batch_store(
    inner: MemoryIdleClusterBatchStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterBatchStore:
    return CachedIdleClusterBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterBatchQuery:
    """Selects idle cluster batches. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterBatch) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterBatch]) -> list[IdleClusterBatch]:
        matched: list[IdleClusterBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_batches(store: IdleClusterBatchStore, query: IdleClusterBatchQuery) -> list[IdleClusterBatch]:
    return query.apply(store.list())


@dataclass
class IdleClusterBatchReport:
    """Totals of idle cluster batches by category."""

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


def build_idle_cluster_batch_report(
    title: str,
    items: list[IdleClusterBatch],
    clock: Clock,
) -> IdleClusterBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_idle_cluster_batch(score: float) -> str:
    """Names the band a idle cluster batch score falls in."""
    if score < 16.2:
        return "low"
    if score < 80.1:
        return "watch"
    return "minimal"


def normalize_idle_cluster_batch_code(code: str) -> str:
    """Puts a idle cluster batch code in its canonical ICB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICB-"):
        return clean
    return f"ICB-{clean.replace(' ', '-')}"


def idle_cluster_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_idle_cluster_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_query_cost_assignments_for_batch(items: list[QueryCostAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_idle_cluster_batches_from_assignment(items: list[QueryCostAssignment]) -> list[IdleClusterBatch]:
    out: list[IdleClusterBatch] = []
    for item in items:
        derived = new_idle_cluster_batch(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_idle_cluster_batch(item: IdleClusterBatch) -> str:
    return query_cost_assignment_bucket(item.adjusted_exposure())
