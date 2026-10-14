"""Batched idle cluster cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedIdleClusterCycleStatus(StrEnum):
    """Where a batched idle cluster cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedIdleClusterCycle:
    """A batched idle cluster cycle as the idle cluster team keeps it."""

    code: str
    title: str
    revision: int
    capacity: int
    cost: float
    locale: str
    null_ratio: float
    region: str
    status: BatchedIdleClusterCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedIdleClusterCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedIdleClusterCycleStatus) -> bool:
        match self.status:
            case BatchedIdleClusterCycleStatus.PLANNED:
                return next_ == BatchedIdleClusterCycleStatus.COMPLETED or next_ == BatchedIdleClusterCycleStatus.CANCELLED
            case BatchedIdleClusterCycleStatus.SCHEDULED:
                match next_:
                    case BatchedIdleClusterCycleStatus.COMPLETED | BatchedIdleClusterCycleStatus.CANCELLED:
                        return True
                return False
            case BatchedIdleClusterCycleStatus.IN_PROGRESS:
                return next_ == BatchedIdleClusterCycleStatus.COMPLETED or next_ == BatchedIdleClusterCycleStatus.CANCELLED
            case BatchedIdleClusterCycleStatus.COMPLETED:
                return next_ == BatchedIdleClusterCycleStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedIdleClusterCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched idle cluster cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'batched idle cluster cycle'} {self.code}"

    def net_load(self) -> float:
        return round(self.null_ratio * float(self.capacity), 2)

    def copy(self) -> BatchedIdleClusterCycle:
        return BatchedIdleClusterCycle(
            code=self.code,
            title=self.title,
            revision=self.revision,
            capacity=self.capacity,
            cost=self.cost,
            locale=self.locale,
            null_ratio=self.null_ratio,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_idle_cluster_cycle(code: str, title: str) -> BatchedIdleClusterCycle:
    """Starts a batched idle cluster cycle in status planned."""
    return BatchedIdleClusterCycle(
        code=code,
        title=title,
        revision=0,
        capacity=0,
        cost=0.0,
        locale="",
        null_ratio=0.0,
        region="",
        status=BatchedIdleClusterCycleStatus.PLANNED,
    )


class BatchedIdleClusterCycleRule(Protocol):
    """A rule a batched idle cluster cycle must pass. Check returns its problems, or none."""

    def check(self, item: BatchedIdleClusterCycle) -> list[str]: ...


@dataclass
class BatchedIdleClusterCycleLocaleLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterCycle) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterCycleRequiredLocaleRule:
    message: str

    def check(self, item: BatchedIdleClusterCycle) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterCycleAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: BatchedIdleClusterCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is stale"]
        return []


@dataclass
class BatchedIdleClusterCycleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedIdleClusterCycle) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedIdleClusterCycleValidator:
    """Runs every rule of a batched idle cluster cycle."""

    rules: list[BatchedIdleClusterCycleRule]

    def validate(self, item: BatchedIdleClusterCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedIdleClusterCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedIdleClusterCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_idle_cluster_cycle_validator() -> BatchedIdleClusterCycleValidator:
    return BatchedIdleClusterCycleValidator(
        rules=[BatchedIdleClusterCycleLocaleLengthRule(max_length=120), BatchedIdleClusterCycleRequiredLocaleRule(message="batched idle cluster cycle needs an entry"), BatchedIdleClusterCycleAllowedLocaleRule(allowed=["legacy", "manual"]), BatchedIdleClusterCycleRevisionRangeRule(min=255, max=1000)],
    )


class BatchedIdleClusterCycleStore(Protocol):
    """Keeps batched idle cluster cycles by code."""

    def find(self, code: str) -> BatchedIdleClusterCycle | None: ...

    def save(self, item: BatchedIdleClusterCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedIdleClusterCycle]: ...


@dataclass
class MemoryBatchedIdleClusterCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedIdleClusterCycle]
    order: list[str]

    def find(self, code: str) -> BatchedIdleClusterCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedIdleClusterCycle) -> None:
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

    def list(self) -> list[BatchedIdleClusterCycle]:
        out: list[BatchedIdleClusterCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_idle_cluster_cycle_store() -> BatchedIdleClusterCycleStore:
    return MemoryBatchedIdleClusterCycleStore(items={}, order=[])


@dataclass
class CachedBatchedIdleClusterCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedIdleClusterCycleStore
    entries: dict[str, BatchedIdleClusterCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedIdleClusterCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedIdleClusterCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedIdleClusterCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedIdleClusterCycle]:
        return self.inner.list()


def new_cached_batched_idle_cluster_cycle_store(
    inner: MemoryBatchedIdleClusterCycleStore,
    ttl: int,
    clock: Clock,
) -> BatchedIdleClusterCycleStore:
    return CachedBatchedIdleClusterCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedIdleClusterCycleQuery:
    """Selects batched idle cluster cycles. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedIdleClusterCycle) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedIdleClusterCycle]) -> list[BatchedIdleClusterCycle]:
        matched: list[BatchedIdleClusterCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_idle_cluster_cycles(
    store: BatchedIdleClusterCycleStore,
    query: BatchedIdleClusterCycleQuery,
) -> list[BatchedIdleClusterCycle]:
    return query.apply(store.list())


@dataclass
class BatchedIdleClusterCycleView:
    """How screens and exports show a batched idle cluster cycle."""

    code: str
    title: str
    revision: str
    capacity: str
    cost: str
    locale: str
    null_ratio: str
    region: str
    status_label: str


def to_batched_idle_cluster_cycle_view(item: BatchedIdleClusterCycle) -> BatchedIdleClusterCycleView:
    return BatchedIdleClusterCycleView(
        code=truncate(item.code, 64),
        title=item.title,
        revision=str(item.revision),
        capacity=str(item.capacity),
        cost=format(item.cost, ".2f"),
        locale=item.locale,
        null_ratio=format(item.null_ratio, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_batched_idle_cluster_cycle_views(items: list[BatchedIdleClusterCycle]) -> list[BatchedIdleClusterCycleView]:
    views: list[BatchedIdleClusterCycleView] = []
    for item in items:
        views.append(to_batched_idle_cluster_cycle_view(item))
    return views


def sum_batched_idle_cluster_cycle_view(view: BatchedIdleClusterCycleView) -> float:
    parsed_revision = int(view.revision)
    parsed_capacity = int(view.capacity)
    parsed_cost = float(view.cost)
    return float(parsed_revision) + float(parsed_capacity) + parsed_cost


@dataclass
class BatchedIdleClusterCycleWorkflow:
    """Moves batched idle cluster cycles through their life cycle and keeps a journal of what it did."""

    store: BatchedIdleClusterCycleStore
    validator: BatchedIdleClusterCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched idle cluster cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedIdleClusterCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched idle cluster cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedIdleClusterCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_idle_cluster_cycle_workflow(
    store: BatchedIdleClusterCycleStore,
    clock: Clock,
) -> BatchedIdleClusterCycleWorkflow:
    return BatchedIdleClusterCycleWorkflow(
        store=store,
        validator=default_batched_idle_cluster_cycle_validator(),
        clock=clock,
        journal=[],
    )


def probe_batched_idle_cluster_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-idle-cluster-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_idle_cluster_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_idle_cluster_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_idle_cluster_cycle_code(code: str) -> str:
    """Puts a batched idle cluster cycle code in its canonical BICC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BICC-"):
        return clean
    return f"BICC-{clean.replace(' ', '-')}"
