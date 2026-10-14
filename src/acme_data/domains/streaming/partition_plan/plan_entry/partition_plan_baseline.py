"""Partition plan baselines: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.digest.consumer_lag_batch import ConsumerLagBatch
from acme_data.domains.streaming.consumer_lag.digest.strict_consumer_lag_allocation import (
    strict_consumer_lag_allocation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanBaselineStatus(StrEnum):
    """Where a partition plan baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PartitionPlanBaseline:
    """A partition plan baseline. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    partition: str
    dataset_id: str
    active: bool
    notes: str
    cost: float
    status: PartitionPlanBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanBaselineStatus) -> bool:
        match self.status:
            case PartitionPlanBaselineStatus.CREATED:
                match next_:
                    case PartitionPlanBaselineStatus.PUBLISHED:
                        return True
                return False
            case PartitionPlanBaselineStatus.VALIDATED:
                match next_:
                    case PartitionPlanBaselineStatus.PUBLISHED:
                        return True
                return False
            case PartitionPlanBaselineStatus.PUBLISHED:
                match next_:
                    case PartitionPlanBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(self.weight - self.cost, 2)

    def copy(self) -> PartitionPlanBaseline:
        return PartitionPlanBaseline(
            code=self.code,
            title=self.title,
            weight=self.weight,
            partition=self.partition,
            dataset_id=self.dataset_id,
            active=self.active,
            notes=self.notes,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_baseline(code: str, title: str) -> PartitionPlanBaseline:
    """Starts a partition plan baseline in status created."""
    return PartitionPlanBaseline(
        code=code,
        title=title,
        weight=0.0,
        partition="",
        dataset_id="",
        active=False,
        notes="",
        cost=0.0,
        status=PartitionPlanBaselineStatus.CREATED,
    )


class PartitionPlanBaselineRule(Protocol):
    """A rule a partition plan baseline must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanBaseline) -> list[str]: ...


@dataclass
class PartitionPlanBaselineRequiredPartitionRule:
    message: str

    def check(self, item: PartitionPlanBaseline) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanBaselinePartitionLengthRule:
    max_length: int

    def check(self, item: PartitionPlanBaseline) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanBaselineCostRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanBaseline) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanBaselineActiveGuardRule:
    limit: float

    def check(self, item: PartitionPlanBaseline) -> list[str]:
        if item.active and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while active"]
        return []


@dataclass
class PartitionPlanBaselineTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanBaselineRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanBaselineValidator:
    """Runs every rule of a partition plan baseline."""

    rules: list[PartitionPlanBaselineRule]

    def validate(self, item: PartitionPlanBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_baseline_validator() -> PartitionPlanBaselineValidator:
    return PartitionPlanBaselineValidator(
        rules=[PartitionPlanBaselineRequiredPartitionRule(message="partition plan baseline needs a value"), PartitionPlanBaselinePartitionLengthRule(max_length=16), PartitionPlanBaselineCostRangeRule(min=7.0, max=2372.3), PartitionPlanBaselineActiveGuardRule(limit=7.1), PartitionPlanBaselineTitleLengthRule(max_length=120), PartitionPlanBaselineRequiredTitleRule(message="partition plan baseline needs a value")],
    )


class PartitionPlanBaselineStore(Protocol):
    """Keeps partition plan baselines by code."""

    def find(self, code: str) -> PartitionPlanBaseline | None: ...

    def save(self, item: PartitionPlanBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanBaseline]: ...


@dataclass
class MemoryPartitionPlanBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanBaseline]
    order: list[str]

    def find(self, code: str) -> PartitionPlanBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanBaseline) -> None:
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

    def list(self) -> list[PartitionPlanBaseline]:
        out: list[PartitionPlanBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_baseline_store() -> PartitionPlanBaselineStore:
    return MemoryPartitionPlanBaselineStore(items={}, order=[])


@dataclass
class CachedPartitionPlanBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanBaselineStore
    entries: dict[str, PartitionPlanBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanBaseline]:
        return self.inner.list()


def new_cached_partition_plan_baseline_store(
    inner: MemoryPartitionPlanBaselineStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanBaselineStore:
    return CachedPartitionPlanBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanBaselineQuery:
    """Selects partition plan baselines. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanBaseline]) -> list[PartitionPlanBaseline]:
        matched: list[PartitionPlanBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_baselines(
    store: PartitionPlanBaselineStore,
    query: PartitionPlanBaselineQuery,
) -> list[PartitionPlanBaseline]:
    return query.apply(store.list())


@dataclass
class PartitionPlanBaselineView:
    """How screens and exports show a partition plan baseline."""

    code: str
    title: str
    weight: str
    partition: str
    dataset_id: str
    active: str
    notes: str
    cost_text: str
    status_label: str


def to_partition_plan_baseline_view(item: PartitionPlanBaseline) -> PartitionPlanBaselineView:
    return PartitionPlanBaselineView(
        code=item.code,
        title=truncate(item.title, 80),
        weight=format(item.weight, ".2f"),
        partition=item.partition,
        dataset_id=item.dataset_id,
        active=f"{item.active}",
        notes=item.notes,
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_baseline_views(items: list[PartitionPlanBaseline]) -> list[PartitionPlanBaselineView]:
    views: list[PartitionPlanBaselineView] = []
    for item in items:
        views.append(to_partition_plan_baseline_view(item))
    return views


def sum_partition_plan_baseline_view(view: PartitionPlanBaselineView) -> float:
    parsed_weight = float(view.weight)
    parsed_cost = float(view.cost_text)
    return parsed_weight + parsed_cost


@dataclass
class PartitionPlanBaselineReport:
    """Totals of partition plan baselines by title."""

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


def build_partition_plan_baseline_report(
    title: str,
    items: list[PartitionPlanBaseline],
    clock: Clock,
) -> PartitionPlanBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PartitionPlanBaselineWorkflow:
    """Moves partition plan baselines through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanBaselineStore
    validator: PartitionPlanBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_partition_plan_baseline_workflow(
    store: PartitionPlanBaselineStore,
    clock: Clock,
) -> PartitionPlanBaselineWorkflow:
    return PartitionPlanBaselineWorkflow(
        store=store,
        validator=default_partition_plan_baseline_validator(),
        clock=clock,
        journal=[],
    )


def merge_partition_plan_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_baseline_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def partition_plan_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_consumer_lag_batches_for_baseline(items: list[ConsumerLagBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_partition_plan_baselines_from_batch(items: list[ConsumerLagBatch]) -> list[PartitionPlanBaseline]:
    out: list[PartitionPlanBaseline] = []
    for item in items:
        derived = new_partition_plan_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_partition_plan_baseline(item: PartitionPlanBaseline) -> str:
    return strict_consumer_lag_allocation_bucket(item.weighted_exposure())
