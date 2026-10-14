"""Primary view batches: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.digest.dimension_metric import DimensionMetric
from acme_data.domains.semantic.dimension.digest.dimension_quota import normalize_dimension_quota_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryViewBatchStatus(StrEnum):
    """Where a primary view batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryViewBatch:
    """A primary view batch as the view team keeps it."""

    code: str
    label: str
    discount: float
    grace_days: int
    priority: int
    weight: float
    window_days: int
    owner_team: str
    watermark: int
    status: PrimaryViewBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryViewBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryViewBatchStatus) -> bool:
        match self.status:
            case PrimaryViewBatchStatus.CREATED:
                return next_ == PrimaryViewBatchStatus.PUBLISHED or next_ == PrimaryViewBatchStatus.RETIRED
            case PrimaryViewBatchStatus.VALIDATED:
                return next_ == PrimaryViewBatchStatus.PUBLISHED
            case PrimaryViewBatchStatus.PUBLISHED:
                match next_:
                    case PrimaryViewBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryViewBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary view batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(self.discount * float(self.watermark), 2)

    def copy(self) -> PrimaryViewBatch:
        return PrimaryViewBatch(
            code=self.code,
            label=self.label,
            discount=self.discount,
            grace_days=self.grace_days,
            priority=self.priority,
            weight=self.weight,
            window_days=self.window_days,
            owner_team=self.owner_team,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_view_batch(code: str, label: str) -> PrimaryViewBatch:
    """Starts a primary view batch in status created."""
    return PrimaryViewBatch(
        code=code,
        label=label,
        discount=0.0,
        grace_days=0,
        priority=0,
        weight=0.0,
        window_days=0,
        owner_team="",
        watermark=0,
        status=PrimaryViewBatchStatus.CREATED,
    )


class PrimaryViewBatchStore(Protocol):
    """Keeps primary view batches by code."""

    def find(self, code: str) -> PrimaryViewBatch | None: ...

    def save(self, item: PrimaryViewBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryViewBatch]: ...


@dataclass
class MemoryPrimaryViewBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryViewBatch]
    order: list[str]

    def find(self, code: str) -> PrimaryViewBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryViewBatch) -> None:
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

    def list(self) -> list[PrimaryViewBatch]:
        out: list[PrimaryViewBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_view_batch_store() -> PrimaryViewBatchStore:
    return MemoryPrimaryViewBatchStore(items={}, order=[])


@dataclass
class CachedPrimaryViewBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryViewBatchStore
    entries: dict[str, PrimaryViewBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryViewBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryViewBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryViewBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryViewBatch]:
        return self.inner.list()


def new_cached_primary_view_batch_store(
    inner: MemoryPrimaryViewBatchStore,
    ttl: int,
    clock: Clock,
) -> PrimaryViewBatchStore:
    return CachedPrimaryViewBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryViewBatchQuery:
    """Selects primary view batches. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryViewBatch) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryViewBatch]) -> list[PrimaryViewBatch]:
        matched: list[PrimaryViewBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_view_batches(store: PrimaryViewBatchStore, query: PrimaryViewBatchQuery) -> list[PrimaryViewBatch]:
    return query.apply(store.list())


class PrimaryViewBatchAdjuster(Protocol):
    """One step of the primary view batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryViewBatch, value: float) -> float: ...


@dataclass
class CapPrimaryViewBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryViewBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryViewBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryViewBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamPrimaryViewBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PrimaryViewBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryViewBatchGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: PrimaryViewBatch, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class RoundingPrimaryViewBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryViewBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryViewBatchEngine:
    """Runs the primary view batch steps in order and keeps a trace of each."""

    steps: list[PrimaryViewBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryViewBatch) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[PrimaryViewBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_view_batch_engine(flags: Registry) -> PrimaryViewBatchEngine:
    return PrimaryViewBatchEngine(
        steps=[CapPrimaryViewBatchAdjuster(cap=36320.0), FlaggedPrimaryViewBatchAdjuster(flags=flags, flag="primary-view-batch-pending", percent=-3.3), OwnerTeamPrimaryViewBatchAdjuster(factors={"retail": 1.09}), PrimaryViewBatchGraceDaysOffsetAdjuster(weight=0.86), RoundingPrimaryViewBatchAdjuster(step=0.5)],
        trace=[],
        floor=1.6,
        ceiling=59276.8,
    )


@dataclass
class PrimaryViewBatchView:
    """How screens and exports show a primary view batch."""

    code: str
    label: str
    discount_text: str
    grace_days: str
    priority: str
    weight_text: str
    window_days: str
    owner_team: str
    watermark: str
    status_label: str


def to_primary_view_batch_view(item: PrimaryViewBatch) -> PrimaryViewBatchView:
    return PrimaryViewBatchView(
        code=item.code,
        label=item.label,
        discount_text=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        priority=str(item.priority),
        weight_text=format(item.weight, ".2f"),
        window_days=str(item.window_days),
        owner_team=item.owner_team,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_primary_view_batch_views(items: list[PrimaryViewBatch]) -> list[PrimaryViewBatchView]:
    views: list[PrimaryViewBatchView] = []
    for item in items:
        views.append(to_primary_view_batch_view(item))
    return views


def sum_primary_view_batch_view(view: PrimaryViewBatchView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_grace_days = int(view.grace_days)
    parsed_priority = int(view.priority)
    return parsed_discount + float(parsed_grace_days) + float(parsed_priority)


@dataclass
class PrimaryViewBatchReport:
    """Totals of primary view batches by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_primary_view_batch_report(
    title: str,
    items: list[PrimaryViewBatch],
    clock: Clock,
) -> PrimaryViewBatchReport:
    groups: dict[str, list[PrimaryViewBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryViewBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return PrimaryViewBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_view_batch_code(code: str) -> str:
    """Puts a primary view batch code in its canonical PVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVB-"):
        return clean
    return f"PVB-{clean.replace(' ', '-')}"


def primary_view_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_view_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74038.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74038.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_dimension_metrics_for_batch(items: list[DimensionMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_primary_view_batches_from_metric(items: list[DimensionMetric]) -> list[PrimaryViewBatch]:
    out: list[PrimaryViewBatch] = []
    for item in items:
        derived = new_primary_view_batch(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_primary_view_batch(item: PrimaryViewBatch) -> str:
    return normalize_dimension_quota_code(item.code)
