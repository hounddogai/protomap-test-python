"""Batched storage tier items: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.threshold.global_budget_estimate import GlobalBudgetEstimate
from acme_data.domains.costops.budget.threshold.legacy_budget_threshold import legacy_budget_threshold_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedStorageTierItemStatus(StrEnum):
    """Where a batched storage tier item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedStorageTierItem:
    """One batched storage tier item, with what the planners need to act on it."""

    code: str
    name: str
    job_id: str
    attributes: dict[str, str]
    row_count: int
    limit: int
    description: str
    freshness_hours: int
    currency: str
    feature_name: str
    status: BatchedStorageTierItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStorageTierItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedStorageTierItemStatus) -> bool:
        match self.status:
            case BatchedStorageTierItemStatus.OPEN:
                match next_:
                    case BatchedStorageTierItemStatus.RESOLVED | BatchedStorageTierItemStatus.ARCHIVED:
                        return True
                return False
            case BatchedStorageTierItemStatus.IN_REVIEW:
                return next_ == BatchedStorageTierItemStatus.RESOLVED or next_ == BatchedStorageTierItemStatus.REOPENED
            case BatchedStorageTierItemStatus.RESOLVED:
                return next_ == BatchedStorageTierItemStatus.REOPENED or next_ == BatchedStorageTierItemStatus.ARCHIVED
            case BatchedStorageTierItemStatus.REOPENED:
                match next_:
                    case BatchedStorageTierItemStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedStorageTierItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched storage tier item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) - float(self.row_count), 2)

    def copy(self) -> BatchedStorageTierItem:
        return BatchedStorageTierItem(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            attributes=self.attributes,
            row_count=self.row_count,
            limit=self.limit,
            description=self.description,
            freshness_hours=self.freshness_hours,
            currency=self.currency,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_storage_tier_item(code: str, name: str) -> BatchedStorageTierItem:
    """Starts a batched storage tier item in status open."""
    return BatchedStorageTierItem(
        code=code,
        name=name,
        job_id="",
        attributes={},
        row_count=0,
        limit=0,
        description="",
        freshness_hours=0,
        currency="",
        feature_name="",
        status=BatchedStorageTierItemStatus.OPEN,
    )


class BatchedStorageTierItemRule(Protocol):
    """A rule a batched storage tier item must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStorageTierItem) -> list[str]: ...


@dataclass
class BatchedStorageTierItemFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: BatchedStorageTierItem) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class BatchedStorageTierItemRequiredJobIdRule:
    message: str

    def check(self, item: BatchedStorageTierItem) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStorageTierItemRequiredDescriptionRule:
    message: str

    def check(self, item: BatchedStorageTierItem) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStorageTierItemCodeLengthRule:
    max_length: int

    def check(self, item: BatchedStorageTierItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStorageTierItemValidator:
    """Runs every rule of a batched storage tier item."""

    rules: list[BatchedStorageTierItemRule]

    def validate(self, item: BatchedStorageTierItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStorageTierItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStorageTierItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_storage_tier_item_validator() -> BatchedStorageTierItemValidator:
    return BatchedStorageTierItemValidator(
        rules=[BatchedStorageTierItemFreshnessHoursRangeRule(min=255, max=255), BatchedStorageTierItemRequiredJobIdRule(message="batched storage tier item needs an entry"), BatchedStorageTierItemRequiredDescriptionRule(message="batched storage tier item needs this field"), BatchedStorageTierItemCodeLengthRule(max_length=16)],
    )


class BatchedStorageTierItemStore(Protocol):
    """Keeps batched storage tier items by code."""

    def find(self, code: str) -> BatchedStorageTierItem | None: ...

    def save(self, item: BatchedStorageTierItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedStorageTierItem]: ...


@dataclass
class MemoryBatchedStorageTierItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedStorageTierItem]
    order: list[str]

    def find(self, code: str) -> BatchedStorageTierItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedStorageTierItem) -> None:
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

    def list(self) -> list[BatchedStorageTierItem]:
        out: list[BatchedStorageTierItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_storage_tier_item_store() -> BatchedStorageTierItemStore:
    return MemoryBatchedStorageTierItemStore(items={}, order=[])


@dataclass
class CachedBatchedStorageTierItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedStorageTierItemStore
    entries: dict[str, BatchedStorageTierItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedStorageTierItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedStorageTierItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedStorageTierItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedStorageTierItem]:
        return self.inner.list()


def new_cached_batched_storage_tier_item_store(
    inner: MemoryBatchedStorageTierItemStore,
    ttl: int,
    clock: Clock,
) -> BatchedStorageTierItemStore:
    return CachedBatchedStorageTierItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedStorageTierItemQuery:
    """Selects batched storage tier items. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedStorageTierItem) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedStorageTierItem]) -> list[BatchedStorageTierItem]:
        matched: list[BatchedStorageTierItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_storage_tier_items(
    store: BatchedStorageTierItemStore,
    query: BatchedStorageTierItemQuery,
) -> list[BatchedStorageTierItem]:
    return query.apply(store.list())


class BatchedStorageTierItemStep(Protocol):
    """One step of the batched storage tier item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedStorageTierItem, value: float) -> float: ...


@dataclass
class NameBatchedStorageTierItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedStorageTierItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedStorageTierItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedStorageTierItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedStorageTierItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedStorageTierItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedStorageTierItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedStorageTierItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedStorageTierItemEngine:
    """Runs the batched storage tier item steps in order and keeps a trace of each."""

    steps: list[BatchedStorageTierItemStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedStorageTierItem) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedStorageTierItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_storage_tier_item_engine() -> BatchedStorageTierItemEngine:
    return BatchedStorageTierItemEngine(
        steps=[NameBatchedStorageTierItemAdjuster(factors={"online": 0.87}), PercentBatchedStorageTierItemAdjuster(percent=-6.0), RoundingBatchedStorageTierItemAdjuster(step=0.05), CapBatchedStorageTierItemAdjuster(cap=35018.0)],
        trace=[],
        floor=2.7,
        ceiling=21135.1,
    )


def batched_storage_tier_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_batched_storage_tier_item(score: float) -> str:
    """Names the band a batched storage tier item score falls in."""
    if score < 52.9:
        return "watch"
    if score < 83.6:
        return "minimal"
    if score < 94.2:
        return "medium"
    return "critical"


def summarize_global_budget_estimates_for_item(items: list[GlobalBudgetEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_batched_storage_tier_items_from_estimate(
    items: list[GlobalBudgetEstimate],
) -> list[BatchedStorageTierItem]:
    out: list[BatchedStorageTierItem] = []
    for item in items:
        derived = new_batched_storage_tier_item(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_batched_storage_tier_item(item: BatchedStorageTierItem) -> float:
    return legacy_budget_threshold_weight(2, True)
