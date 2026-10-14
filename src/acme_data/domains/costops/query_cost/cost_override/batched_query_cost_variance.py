"""Batched query cost variances: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.bundle.regional_query_cost_bundle import (
    RegionalQueryCostBundle,
    regional_query_cost_bundle_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedQueryCostVarianceStatus(StrEnum):
    """Where a batched query cost variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedQueryCostVariance:
    """One batched query cost variance, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    partition: str
    dataset_id: str
    quantity: int
    grace_days: int
    status: BatchedQueryCostVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQueryCostVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedQueryCostVarianceStatus) -> bool:
        match self.status:
            case BatchedQueryCostVarianceStatus.OPEN:
                return next_ == BatchedQueryCostVarianceStatus.REOPENED or next_ == BatchedQueryCostVarianceStatus.ARCHIVED
            case BatchedQueryCostVarianceStatus.IN_REVIEW:
                match next_:
                    case BatchedQueryCostVarianceStatus.REOPENED:
                        return True
                return False
            case BatchedQueryCostVarianceStatus.RESOLVED:
                return next_ == BatchedQueryCostVarianceStatus.REOPENED or next_ == BatchedQueryCostVarianceStatus.ARCHIVED
            case BatchedQueryCostVarianceStatus.REOPENED:
                return next_ == BatchedQueryCostVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedQueryCostVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched query cost variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched query cost variance'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) - float(self.batch_size), 2)

    def copy(self) -> BatchedQueryCostVariance:
        return BatchedQueryCostVariance(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            partition=self.partition,
            dataset_id=self.dataset_id,
            quantity=self.quantity,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_query_cost_variance(code: str, name: str) -> BatchedQueryCostVariance:
    """Starts a batched query cost variance in status open."""
    return BatchedQueryCostVariance(
        code=code,
        name=name,
        batch_size=0,
        partition="",
        dataset_id="",
        quantity=0,
        grace_days=0,
        status=BatchedQueryCostVarianceStatus.OPEN,
    )


class BatchedQueryCostVarianceRule(Protocol):
    """A rule a batched query cost variance must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQueryCostVariance) -> list[str]: ...


@dataclass
class BatchedQueryCostVarianceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BatchedQueryCostVariance) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BatchedQueryCostVarianceNameLengthRule:
    max_length: int

    def check(self, item: BatchedQueryCostVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQueryCostVarianceRequiredNameRule:
    message: str

    def check(self, item: BatchedQueryCostVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQueryCostVarianceCodePrefixRule:
    prefix: str

    def check(self, item: BatchedQueryCostVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedQueryCostVarianceRequiredPartitionRule:
    message: str

    def check(self, item: BatchedQueryCostVariance) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQueryCostVarianceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: BatchedQueryCostVariance) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedQueryCostVarianceValidator:
    """Runs every rule of a batched query cost variance."""

    rules: list[BatchedQueryCostVarianceRule]

    def validate(self, item: BatchedQueryCostVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedQueryCostVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQueryCostVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_query_cost_variance_validator() -> BatchedQueryCostVarianceValidator:
    return BatchedQueryCostVarianceValidator(
        rules=[BatchedQueryCostVarianceBatchSizeRangeRule(min=64, max=3600), BatchedQueryCostVarianceNameLengthRule(max_length=16), BatchedQueryCostVarianceRequiredNameRule(message="batched query cost variance needs this field"), BatchedQueryCostVarianceCodePrefixRule(prefix="REF"), BatchedQueryCostVarianceRequiredPartitionRule(message="batched query cost variance needs a value"), BatchedQueryCostVarianceGraceDaysRangeRule(min=16, max=1000)],
    )


class BatchedQueryCostVarianceStore(Protocol):
    """Keeps batched query cost variances by code."""

    def find(self, code: str) -> BatchedQueryCostVariance | None: ...

    def save(self, item: BatchedQueryCostVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQueryCostVariance]: ...


@dataclass
class MemoryBatchedQueryCostVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQueryCostVariance]
    order: list[str]

    def find(self, code: str) -> BatchedQueryCostVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQueryCostVariance) -> None:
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

    def list(self) -> list[BatchedQueryCostVariance]:
        out: list[BatchedQueryCostVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_query_cost_variance_store() -> BatchedQueryCostVarianceStore:
    return MemoryBatchedQueryCostVarianceStore(items={}, order=[])


@dataclass
class CachedBatchedQueryCostVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQueryCostVarianceStore
    entries: dict[str, BatchedQueryCostVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQueryCostVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQueryCostVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQueryCostVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQueryCostVariance]:
        return self.inner.list()


def new_cached_batched_query_cost_variance_store(
    inner: MemoryBatchedQueryCostVarianceStore,
    ttl: int,
    clock: Clock,
) -> BatchedQueryCostVarianceStore:
    return CachedBatchedQueryCostVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQueryCostVarianceQuery:
    """Selects batched query cost variances. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQueryCostVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQueryCostVariance]) -> list[BatchedQueryCostVariance]:
        matched: list[BatchedQueryCostVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_query_cost_variances(
    store: BatchedQueryCostVarianceStore,
    query: BatchedQueryCostVarianceQuery,
) -> list[BatchedQueryCostVariance]:
    return query.apply(store.list())


@dataclass
class BatchedQueryCostVarianceView:
    """How screens and exports show a batched query cost variance."""

    code: str
    name: str
    batch_size: str
    partition: str
    dataset_id_text: str
    quantity_text: str
    grace_days: str
    status_label: str


def to_batched_query_cost_variance_view(item: BatchedQueryCostVariance) -> BatchedQueryCostVarianceView:
    return BatchedQueryCostVarianceView(
        code=item.code,
        name=truncate(item.name, 40),
        batch_size=str(item.batch_size),
        partition=truncate(item.partition, 80),
        dataset_id_text=item.dataset_id,
        quantity_text=str(item.quantity),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_batched_query_cost_variance_views(
    items: list[BatchedQueryCostVariance],
) -> list[BatchedQueryCostVarianceView]:
    views: list[BatchedQueryCostVarianceView] = []
    for item in items:
        views.append(to_batched_query_cost_variance_view(item))
    return views


def sum_batched_query_cost_variance_view(view: BatchedQueryCostVarianceView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_quantity = int(view.quantity_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_batch_size) + float(parsed_quantity) + float(parsed_grace_days)


@dataclass
class BatchedQueryCostVarianceReport:
    """Totals of batched query cost variances by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_batched_query_cost_variance_report(
    title: str,
    items: list[BatchedQueryCostVariance],
    clock: Clock,
) -> BatchedQueryCostVarianceReport:
    groups: dict[str, list[BatchedQueryCostVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedQueryCostVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return BatchedQueryCostVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedQueryCostVarianceDesk:
    """Moves batched query cost variances through their life cycle and keeps a journal of what it did."""

    store: BatchedQueryCostVarianceStore
    validator: BatchedQueryCostVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched query cost variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedQueryCostVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched query cost variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedQueryCostVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_batched_query_cost_variance_desk(
    store: BatchedQueryCostVarianceStore,
    clock: Clock,
) -> BatchedQueryCostVarianceDesk:
    return BatchedQueryCostVarianceDesk(
        store=store,
        validator=default_batched_query_cost_variance_validator(),
        clock=clock,
        journal=[],
    )


def batched_query_cost_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35572.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35572.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_query_cost_variance(score: float) -> str:
    """Names the band a batched query cost variance score falls in."""
    if score < 54.8:
        return "critical"
    if score < 67.9:
        return "watch"
    if score < 92.0:
        return "elevated"
    return "low"


def batched_query_cost_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_query_cost_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_regional_query_cost_bundles_for_variance(items: list[RegionalQueryCostBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_batched_query_cost_variances_from_bundle(
    items: list[RegionalQueryCostBundle],
) -> list[BatchedQueryCostVariance]:
    out: list[BatchedQueryCostVariance] = []
    for item in items:
        derived = new_batched_query_cost_variance(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_batched_query_cost_variance(item: BatchedQueryCostVariance) -> str:
    return regional_query_cost_bundle_bucket(item.adjusted_exposure())
