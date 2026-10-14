"""Batched export budgets: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.proposal.tiered_notebook_proposal import (
    TieredNotebookProposal,
    classify_tiered_notebook_proposal,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedExportBudgetStatus(StrEnum):
    """Where a batched export budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedExportBudget:
    """A batched export budget. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    sequence: int
    tags: list[str]
    attributes: dict[str, str]
    status: BatchedExportBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExportBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedExportBudgetStatus) -> bool:
        match self.status:
            case BatchedExportBudgetStatus.PLANNED:
                match next_:
                    case BatchedExportBudgetStatus.COMPLETED:
                        return True
                return False
            case BatchedExportBudgetStatus.SCHEDULED:
                return next_ == BatchedExportBudgetStatus.IN_PROGRESS
            case BatchedExportBudgetStatus.IN_PROGRESS:
                match next_:
                    case BatchedExportBudgetStatus.COMPLETED | BatchedExportBudgetStatus.CANCELLED:
                        return True
                return False
            case BatchedExportBudgetStatus.COMPLETED:
                return next_ == BatchedExportBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedExportBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched export budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.sequence) + float(self.quantity), 2)

    def copy(self) -> BatchedExportBudget:
        return BatchedExportBudget(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            sequence=self.sequence,
            tags=self.tags,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_export_budget(code: str, title: str) -> BatchedExportBudget:
    """Starts a batched export budget in status planned."""
    return BatchedExportBudget(
        code=code,
        title=title,
        quantity=0,
        sequence=0,
        tags=[],
        attributes={},
        status=BatchedExportBudgetStatus.PLANNED,
    )


class BatchedExportBudgetStore(Protocol):
    """Keeps batched export budgets by code."""

    def find(self, code: str) -> BatchedExportBudget | None: ...

    def save(self, item: BatchedExportBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExportBudget]: ...


@dataclass
class MemoryBatchedExportBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExportBudget]
    order: list[str]

    def find(self, code: str) -> BatchedExportBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExportBudget) -> None:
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

    def list(self) -> list[BatchedExportBudget]:
        out: list[BatchedExportBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_export_budget_store() -> BatchedExportBudgetStore:
    return MemoryBatchedExportBudgetStore(items={}, order=[])


@dataclass
class CachedBatchedExportBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExportBudgetStore
    entries: dict[str, BatchedExportBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExportBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExportBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExportBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExportBudget]:
        return self.inner.list()


def new_cached_batched_export_budget_store(
    inner: MemoryBatchedExportBudgetStore,
    ttl: int,
    clock: Clock,
) -> BatchedExportBudgetStore:
    return CachedBatchedExportBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExportBudgetQuery:
    """Selects batched export budgets. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExportBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExportBudget]) -> list[BatchedExportBudget]:
        matched: list[BatchedExportBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_export_budgets(
    store: BatchedExportBudgetStore,
    query: BatchedExportBudgetQuery,
) -> list[BatchedExportBudget]:
    return query.apply(store.list())


class BatchedExportBudgetAdjuster(Protocol):
    """One step of the batched export budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExportBudget, value: float) -> float: ...


@dataclass
class RoundingBatchedExportBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedExportBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedExportBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExportBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleBatchedExportBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedExportBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedExportBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExportBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedExportBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExportBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedExportBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExportBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedExportBudgetEngine:
    """Runs the batched export budget steps in order and keeps a trace of each."""

    steps: list[BatchedExportBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedExportBudget) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExportBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_export_budget_engine(flags: Registry) -> BatchedExportBudgetEngine:
    return BatchedExportBudgetEngine(
        steps=[RoundingBatchedExportBudgetAdjuster(step=5.0), PercentBatchedExportBudgetAdjuster(percent=-22.0), TitleBatchedExportBudgetAdjuster(factors={"south": 1.11, "east": 0.71}), FlaggedBatchedExportBudgetAdjuster(flags=flags, flag="batched-export-budget-pending", percent=-9.5), MinimumBatchedExportBudgetAdjuster(minimum=42.0), CapBatchedExportBudgetAdjuster(cap=46258.0)],
        trace=[],
        floor=3.6,
        ceiling=45870.6,
    )


@dataclass
class BatchedExportBudgetView:
    """How screens and exports show a batched export budget."""

    code: str
    title: str
    quantity: str
    sequence_text: str
    status_label: str


def to_batched_export_budget_view(item: BatchedExportBudget) -> BatchedExportBudgetView:
    return BatchedExportBudgetView(
        code=truncate(item.code, 120),
        title=item.title,
        quantity=str(item.quantity),
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_batched_export_budget_views(items: list[BatchedExportBudget]) -> list[BatchedExportBudgetView]:
    views: list[BatchedExportBudgetView] = []
    for item in items:
        views.append(to_batched_export_budget_view(item))
    return views


def sum_batched_export_budget_view(view: BatchedExportBudgetView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_quantity) + float(parsed_sequence)


def classify_batched_export_budget(score: float) -> str:
    """Names the band a batched export budget score falls in."""
    if score < 13.6:
        return "elevated"
    if score < 62.0:
        return "high"
    if score < 93.7:
        return "watch"
    return "minimal"


def merge_batched_export_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_export_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-export-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_notebook_proposals_for_budget(items: list[TieredNotebookProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_export_budgets_from_proposal(items: list[TieredNotebookProposal]) -> list[BatchedExportBudget]:
    out: list[BatchedExportBudget] = []
    for item in items:
        derived = new_batched_export_budget(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_batched_export_budget(item: BatchedExportBudget) -> str:
    return classify_tiered_notebook_proposal(item.projected_load())
