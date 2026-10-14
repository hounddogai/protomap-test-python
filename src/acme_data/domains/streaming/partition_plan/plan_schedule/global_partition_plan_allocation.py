"""Global partition plan allocations: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class GlobalPartitionPlanAllocationStatus(StrEnum):
    """Where a global partition plan allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalPartitionPlanAllocation:
    """A global partition plan allocation as the partition plan team keeps it."""

    code: str
    title: str
    freshness_hours: int
    currency: str
    minimum: float
    accuracy: float
    channel: str
    created_at: int
    dataset_id: str
    status: GlobalPartitionPlanAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPartitionPlanAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalPartitionPlanAllocationStatus) -> bool:
        match self.status:
            case GlobalPartitionPlanAllocationStatus.CREATED:
                return next_ == GlobalPartitionPlanAllocationStatus.VALIDATED
            case GlobalPartitionPlanAllocationStatus.VALIDATED:
                return next_ == GlobalPartitionPlanAllocationStatus.RETIRED
            case GlobalPartitionPlanAllocationStatus.PUBLISHED:
                match next_:
                    case GlobalPartitionPlanAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalPartitionPlanAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global partition plan allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.minimum - float(self.freshness_hours), 2)

    def copy(self) -> GlobalPartitionPlanAllocation:
        return GlobalPartitionPlanAllocation(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            currency=self.currency,
            minimum=self.minimum,
            accuracy=self.accuracy,
            channel=self.channel,
            created_at=self.created_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_partition_plan_allocation(code: str, title: str) -> GlobalPartitionPlanAllocation:
    """Starts a global partition plan allocation in status created."""
    return GlobalPartitionPlanAllocation(
        code=code,
        title=title,
        freshness_hours=0,
        currency="",
        minimum=0.0,
        accuracy=0.0,
        channel="",
        created_at=0,
        dataset_id="",
        status=GlobalPartitionPlanAllocationStatus.CREATED,
    )


class GlobalPartitionPlanAllocationRule(Protocol):
    """A rule a global partition plan allocation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalPartitionPlanAllocation) -> list[str]: ...


@dataclass
class GlobalPartitionPlanAllocationRequiredTitleRule:
    message: str

    def check(self, item: GlobalPartitionPlanAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalPartitionPlanAllocationRequiredCodeRule:
    message: str

    def check(self, item: GlobalPartitionPlanAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalPartitionPlanAllocationTitleLengthRule:
    max_length: int

    def check(self, item: GlobalPartitionPlanAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPartitionPlanAllocationChannelLengthRule:
    max_length: int

    def check(self, item: GlobalPartitionPlanAllocation) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPartitionPlanAllocationValidator:
    """Runs every rule of a global partition plan allocation."""

    rules: list[GlobalPartitionPlanAllocationRule]

    def validate(self, item: GlobalPartitionPlanAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalPartitionPlanAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalPartitionPlanAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_partition_plan_allocation_validator() -> GlobalPartitionPlanAllocationValidator:
    return GlobalPartitionPlanAllocationValidator(
        rules=[GlobalPartitionPlanAllocationRequiredTitleRule(message="global partition plan allocation needs an entry"), GlobalPartitionPlanAllocationRequiredCodeRule(message="global partition plan allocation needs an entry"), GlobalPartitionPlanAllocationTitleLengthRule(max_length=255), GlobalPartitionPlanAllocationChannelLengthRule(max_length=64)],
    )


class GlobalPartitionPlanAllocationStore(Protocol):
    """Keeps global partition plan allocations by code."""

    def find(self, code: str) -> GlobalPartitionPlanAllocation | None: ...

    def save(self, item: GlobalPartitionPlanAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalPartitionPlanAllocation]: ...


@dataclass
class MemoryGlobalPartitionPlanAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalPartitionPlanAllocation]
    order: list[str]

    def find(self, code: str) -> GlobalPartitionPlanAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalPartitionPlanAllocation) -> None:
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

    def list(self) -> list[GlobalPartitionPlanAllocation]:
        out: list[GlobalPartitionPlanAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_partition_plan_allocation_store() -> GlobalPartitionPlanAllocationStore:
    return MemoryGlobalPartitionPlanAllocationStore(items={}, order=[])


@dataclass
class CachedGlobalPartitionPlanAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalPartitionPlanAllocationStore
    entries: dict[str, GlobalPartitionPlanAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalPartitionPlanAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalPartitionPlanAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalPartitionPlanAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalPartitionPlanAllocation]:
        return self.inner.list()


def new_cached_global_partition_plan_allocation_store(
    inner: MemoryGlobalPartitionPlanAllocationStore,
    ttl: int,
    clock: Clock,
) -> GlobalPartitionPlanAllocationStore:
    return CachedGlobalPartitionPlanAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalPartitionPlanAllocationQuery:
    """Selects global partition plan allocations. Empty fields match all."""

    channel: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalPartitionPlanAllocation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalPartitionPlanAllocation]) -> list[GlobalPartitionPlanAllocation]:
        matched: list[GlobalPartitionPlanAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_partition_plan_allocations(
    store: GlobalPartitionPlanAllocationStore,
    query: GlobalPartitionPlanAllocationQuery,
) -> list[GlobalPartitionPlanAllocation]:
    return query.apply(store.list())


@dataclass
class GlobalPartitionPlanAllocationView:
    """How screens and exports show a global partition plan allocation."""

    code: str
    title_text: str
    freshness_hours: str
    currency_text: str
    minimum: str
    accuracy: str
    channel: str
    created_at: str
    dataset_id: str
    status_label: str


def to_global_partition_plan_allocation_view(
    item: GlobalPartitionPlanAllocation,
) -> GlobalPartitionPlanAllocationView:
    return GlobalPartitionPlanAllocationView(
        code=truncate(item.code, 80),
        title_text=item.title,
        freshness_hours=str(item.freshness_hours),
        currency_text=truncate(item.currency, 64),
        minimum=format(item.minimum, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        channel=item.channel,
        created_at=str(item.created_at),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_partition_plan_allocation_views(
    items: list[GlobalPartitionPlanAllocation],
) -> list[GlobalPartitionPlanAllocationView]:
    views: list[GlobalPartitionPlanAllocationView] = []
    for item in items:
        views.append(to_global_partition_plan_allocation_view(item))
    return views


def sum_global_partition_plan_allocation_view(view: GlobalPartitionPlanAllocationView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_minimum = float(view.minimum)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_freshness_hours) + parsed_minimum + parsed_accuracy


def merge_global_partition_plan_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_partition_plan_allocation_code(code: str) -> str:
    """Puts a global partition plan allocation code in its canonical GPPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GPPA-"):
        return clean
    return f"GPPA-{clean.replace(' ', '-')}"


def global_partition_plan_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60019.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60019.0:
            break
        spent += amount
        accepted += 1
    return accepted
