"""Pending partition plan items: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_summary.seasonal_partition_plan_milestone import (
    SeasonalPartitionPlanMilestone,
    classify_seasonal_partition_plan_milestone,
)
from acme_data.domains.streaming.topic.profile.tiered_topic_profile import classify_tiered_topic_profile
from acme_data.domains.streaming.topic.profile.weighted_topic_score import WeightedTopicScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingPartitionPlanItemStatus(StrEnum):
    """Where a pending partition plan item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingPartitionPlanItem:
    """A pending partition plan item as the partition plan team keeps it."""

    code: str
    label: str
    title: str
    ends_at: int
    capacity: int
    timezone: str
    cost: float
    model_id: str
    revision: int
    quantity: int
    status: PendingPartitionPlanItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPartitionPlanItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingPartitionPlanItemStatus) -> bool:
        match self.status:
            case PendingPartitionPlanItemStatus.NEW:
                match next_:
                    case PendingPartitionPlanItemStatus.FAILED:
                        return True
                return False
            case PendingPartitionPlanItemStatus.QUEUED:
                match next_:
                    case PendingPartitionPlanItemStatus.RUNNING | PendingPartitionPlanItemStatus.FAILED:
                        return True
                return False
            case PendingPartitionPlanItemStatus.RUNNING:
                match next_:
                    case PendingPartitionPlanItemStatus.DONE | PendingPartitionPlanItemStatus.FAILED:
                        return True
                return False
            case PendingPartitionPlanItemStatus.DONE:
                return next_ == PendingPartitionPlanItemStatus.FAILED
        return False

    def move_to(self, next_: PendingPartitionPlanItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending partition plan item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(float(self.capacity) + float(self.revision), 2)

    def copy(self) -> PendingPartitionPlanItem:
        return PendingPartitionPlanItem(
            code=self.code,
            label=self.label,
            title=self.title,
            ends_at=self.ends_at,
            capacity=self.capacity,
            timezone=self.timezone,
            cost=self.cost,
            model_id=self.model_id,
            revision=self.revision,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_partition_plan_item(code: str, label: str) -> PendingPartitionPlanItem:
    """Starts a pending partition plan item in status new."""
    return PendingPartitionPlanItem(
        code=code,
        label=label,
        title="",
        ends_at=0,
        capacity=0,
        timezone="",
        cost=0.0,
        model_id="",
        revision=0,
        quantity=0,
        status=PendingPartitionPlanItemStatus.NEW,
    )


class PendingPartitionPlanItemRule(Protocol):
    """A rule a pending partition plan item must pass. Check returns its problems, or none."""

    def check(self, item: PendingPartitionPlanItem) -> list[str]: ...


@dataclass
class PendingPartitionPlanItemCodeLengthRule:
    max_length: int

    def check(self, item: PendingPartitionPlanItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPartitionPlanItemEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingPartitionPlanItem) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class PendingPartitionPlanItemCodePrefixRule:
    prefix: str

    def check(self, item: PendingPartitionPlanItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingPartitionPlanItemRequiredTimezoneRule:
    message: str

    def check(self, item: PendingPartitionPlanItem) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPartitionPlanItemAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: PendingPartitionPlanItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is above maximum"]
        return []


@dataclass
class PendingPartitionPlanItemValidator:
    """Runs every rule of a pending partition plan item."""

    rules: list[PendingPartitionPlanItemRule]

    def validate(self, item: PendingPartitionPlanItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingPartitionPlanItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPartitionPlanItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_partition_plan_item_validator() -> PendingPartitionPlanItemValidator:
    return PendingPartitionPlanItemValidator(
        rules=[PendingPartitionPlanItemCodeLengthRule(max_length=1000), PendingPartitionPlanItemEndsAtRangeRule(min=64, max=86400), PendingPartitionPlanItemCodePrefixRule(prefix="OPS"), PendingPartitionPlanItemRequiredTimezoneRule(message="pending partition plan item needs this field"), PendingPartitionPlanItemAllowedTimezoneRule(allowed=["seasonal", "capped"])],
    )


class PendingPartitionPlanItemStore(Protocol):
    """Keeps pending partition plan items by code."""

    def find(self, code: str) -> PendingPartitionPlanItem | None: ...

    def save(self, item: PendingPartitionPlanItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPartitionPlanItem]: ...


@dataclass
class MemoryPendingPartitionPlanItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPartitionPlanItem]
    order: list[str]

    def find(self, code: str) -> PendingPartitionPlanItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPartitionPlanItem) -> None:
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

    def list(self) -> list[PendingPartitionPlanItem]:
        out: list[PendingPartitionPlanItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_partition_plan_item_store() -> PendingPartitionPlanItemStore:
    return MemoryPendingPartitionPlanItemStore(items={}, order=[])


@dataclass
class CachedPendingPartitionPlanItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPartitionPlanItemStore
    entries: dict[str, PendingPartitionPlanItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPartitionPlanItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPartitionPlanItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPartitionPlanItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPartitionPlanItem]:
        return self.inner.list()


def new_cached_pending_partition_plan_item_store(
    inner: MemoryPendingPartitionPlanItemStore,
    ttl: int,
    clock: Clock,
) -> PendingPartitionPlanItemStore:
    return CachedPendingPartitionPlanItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPartitionPlanItemQuery:
    """Selects pending partition plan items. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPartitionPlanItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPartitionPlanItem]) -> list[PendingPartitionPlanItem]:
        matched: list[PendingPartitionPlanItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_partition_plan_items(
    store: PendingPartitionPlanItemStore,
    query: PendingPartitionPlanItemQuery,
) -> list[PendingPartitionPlanItem]:
    return query.apply(store.list())


class PendingPartitionPlanItemAdjuster(Protocol):
    """One step of the pending partition plan item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingPartitionPlanItem, value: float) -> float: ...


@dataclass
class PendingPartitionPlanItemEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PendingPartitionPlanItem, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentPendingPartitionPlanItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingPartitionPlanItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingPartitionPlanItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingPartitionPlanItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingPartitionPlanItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingPartitionPlanItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingPartitionPlanItemEngine:
    """Runs the pending partition plan item steps in order and keeps a trace of each."""

    steps: list[PendingPartitionPlanItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingPartitionPlanItem) -> float:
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

    def evaluate_all(self, items: list[PendingPartitionPlanItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_partition_plan_item_engine() -> PendingPartitionPlanItemEngine:
    return PendingPartitionPlanItemEngine(
        steps=[PendingPartitionPlanItemEndsAtOffsetAdjuster(weight=0.08), PercentPendingPartitionPlanItemAdjuster(percent=23.9), CapPendingPartitionPlanItemAdjuster(cap=34040.0), RoundingPendingPartitionPlanItemAdjuster(step=0.5)],
        trace=[],
        floor=1.6,
        ceiling=66789.9,
    )


@dataclass
class PendingPartitionPlanItemReport:
    """Totals of pending partition plan items by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_partition_plan_item_report(
    title: str,
    items: list[PendingPartitionPlanItem],
    clock: Clock,
) -> PendingPartitionPlanItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingPartitionPlanItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingPartitionPlanItemWorkflow:
    """Moves pending partition plan items through their life cycle and keeps a journal of what it did."""

    store: PendingPartitionPlanItemStore
    validator: PendingPartitionPlanItemValidator
    clock: Clock
    journal: list[str]
    engine: PendingPartitionPlanItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan item {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingPartitionPlanItemStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingPartitionPlanItemStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan item {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_partition_plan_item_workflow(
    store: PendingPartitionPlanItemStore,
    clock: Clock,
) -> PendingPartitionPlanItemWorkflow:
    return PendingPartitionPlanItemWorkflow(
        store=store,
        validator=default_pending_partition_plan_item_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_partition_plan_item_engine(),
    )


def pending_partition_plan_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_partition_plan_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_pending_partition_plan_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_partition_plan_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94834.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94834.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_topic_scores_for_item(items: list[WeightedTopicScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_pending_partition_plan_items_from_score(
    items: list[WeightedTopicScore],
) -> list[PendingPartitionPlanItem]:
    out: list[PendingPartitionPlanItem] = []
    for item in items:
        derived = new_pending_partition_plan_item(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_pending_partition_plan_item(item: PendingPartitionPlanItem) -> str:
    return classify_tiered_topic_profile(item.projected_total())


def summarize_seasonal_partition_plan_milestones_for_item(
    items: list[SeasonalPartitionPlanMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_pending_partition_plan_items_from_milestone(
    items: list[SeasonalPartitionPlanMilestone],
) -> list[PendingPartitionPlanItem]:
    out: list[PendingPartitionPlanItem] = []
    for item in items:
        derived = new_pending_partition_plan_item(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_pending_partition_plan_item(item: PendingPartitionPlanItem) -> str:
    return classify_seasonal_partition_plan_milestone(item.projected_total())
