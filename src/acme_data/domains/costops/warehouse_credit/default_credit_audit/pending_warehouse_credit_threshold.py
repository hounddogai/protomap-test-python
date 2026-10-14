"""Pending warehouse credit thresholds: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingWarehouseCreditThresholdStatus(StrEnum):
    """Where a pending warehouse credit threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingWarehouseCreditThreshold:
    """One pending warehouse credit threshold, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    segment: str
    archived: bool
    sample_rate: float
    phone: str
    status: PendingWarehouseCreditThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingWarehouseCreditThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingWarehouseCreditThresholdStatus) -> bool:
        match self.status:
            case PendingWarehouseCreditThresholdStatus.PLANNED:
                return next_ == PendingWarehouseCreditThresholdStatus.COMPLETED or next_ == PendingWarehouseCreditThresholdStatus.CANCELLED
            case PendingWarehouseCreditThresholdStatus.SCHEDULED:
                return next_ == PendingWarehouseCreditThresholdStatus.IN_PROGRESS or next_ == PendingWarehouseCreditThresholdStatus.COMPLETED
            case PendingWarehouseCreditThresholdStatus.IN_PROGRESS:
                return next_ == PendingWarehouseCreditThresholdStatus.COMPLETED or next_ == PendingWarehouseCreditThresholdStatus.CANCELLED
            case PendingWarehouseCreditThresholdStatus.COMPLETED:
                return next_ == PendingWarehouseCreditThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: PendingWarehouseCreditThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending warehouse credit threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> PendingWarehouseCreditThreshold:
        return PendingWarehouseCreditThreshold(
            code=self.code,
            label=self.label,
            region=self.region,
            segment=self.segment,
            archived=self.archived,
            sample_rate=self.sample_rate,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_warehouse_credit_threshold(code: str, label: str) -> PendingWarehouseCreditThreshold:
    """Starts a pending warehouse credit threshold in status planned."""
    return PendingWarehouseCreditThreshold(
        code=code,
        label=label,
        region="",
        segment="",
        archived=False,
        sample_rate=0.0,
        phone="",
        status=PendingWarehouseCreditThresholdStatus.PLANNED,
    )


class PendingWarehouseCreditThresholdStore(Protocol):
    """Keeps pending warehouse credit thresholds by code."""

    def find(self, code: str) -> PendingWarehouseCreditThreshold | None: ...

    def save(self, item: PendingWarehouseCreditThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingWarehouseCreditThreshold]: ...


@dataclass
class MemoryPendingWarehouseCreditThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingWarehouseCreditThreshold]
    order: list[str]

    def find(self, code: str) -> PendingWarehouseCreditThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingWarehouseCreditThreshold) -> None:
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

    def list(self) -> list[PendingWarehouseCreditThreshold]:
        out: list[PendingWarehouseCreditThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_warehouse_credit_threshold_store() -> PendingWarehouseCreditThresholdStore:
    return MemoryPendingWarehouseCreditThresholdStore(items={}, order=[])


@dataclass
class CachedPendingWarehouseCreditThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingWarehouseCreditThresholdStore
    entries: dict[str, PendingWarehouseCreditThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingWarehouseCreditThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingWarehouseCreditThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingWarehouseCreditThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingWarehouseCreditThreshold]:
        return self.inner.list()


def new_cached_pending_warehouse_credit_threshold_store(
    inner: MemoryPendingWarehouseCreditThresholdStore,
    ttl: int,
    clock: Clock,
) -> PendingWarehouseCreditThresholdStore:
    return CachedPendingWarehouseCreditThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingWarehouseCreditThresholdQuery:
    """Selects pending warehouse credit thresholds. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingWarehouseCreditThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingWarehouseCreditThreshold]) -> list[PendingWarehouseCreditThreshold]:
        matched: list[PendingWarehouseCreditThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_warehouse_credit_thresholds(
    store: PendingWarehouseCreditThresholdStore,
    query: PendingWarehouseCreditThresholdQuery,
) -> list[PendingWarehouseCreditThreshold]:
    return query.apply(store.list())


class PendingWarehouseCreditThresholdStep(Protocol):
    """One step of the pending warehouse credit threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingWarehouseCreditThreshold, value: float) -> float: ...


@dataclass
class CapPendingWarehouseCreditThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingWarehouseCreditThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingWarehouseCreditThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingWarehouseCreditThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionPendingWarehouseCreditThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PendingWarehouseCreditThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPendingWarehouseCreditThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingWarehouseCreditThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingWarehouseCreditThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingWarehouseCreditThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPendingWarehouseCreditThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingWarehouseCreditThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingWarehouseCreditThresholdEngine:
    """Runs the pending warehouse credit threshold steps in order and keeps a trace of each."""

    steps: list[PendingWarehouseCreditThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingWarehouseCreditThreshold) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PendingWarehouseCreditThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_warehouse_credit_threshold_engine() -> PendingWarehouseCreditThresholdEngine:
    return PendingWarehouseCreditThresholdEngine(
        steps=[CapPendingWarehouseCreditThresholdAdjuster(cap=33092.0), MinimumPendingWarehouseCreditThresholdAdjuster(minimum=35.5), RegionPendingWarehouseCreditThresholdAdjuster(factors={"south": 0.83}), TieredPendingWarehouseCreditThresholdAdjuster(bounds=[620.0, 7427.0, 9884.0], rates=[0.95, 1.04, 0.94]), RoundingPendingWarehouseCreditThresholdAdjuster(step=0.25), PercentPendingWarehouseCreditThresholdAdjuster(percent=18.2)],
        trace=[],
        floor=2.1,
        ceiling=56822.2,
    )


@dataclass
class PendingWarehouseCreditThresholdView:
    """How screens and exports show a pending warehouse credit threshold."""

    code: str
    label: str
    region_text: str
    segment: str
    archived: str
    sample_rate: str
    phone: str
    status_label: str


def to_pending_warehouse_credit_threshold_view(
    item: PendingWarehouseCreditThreshold,
) -> PendingWarehouseCreditThresholdView:
    return PendingWarehouseCreditThresholdView(
        code=item.code,
        label=truncate(item.label, 40),
        region_text=item.region,
        segment=item.segment,
        archived=f"{item.archived}",
        sample_rate=format(item.sample_rate, ".2f"),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_pending_warehouse_credit_threshold_views(
    items: list[PendingWarehouseCreditThreshold],
) -> list[PendingWarehouseCreditThresholdView]:
    views: list[PendingWarehouseCreditThresholdView] = []
    for item in items:
        views.append(to_pending_warehouse_credit_threshold_view(item))
    return views


def sum_pending_warehouse_credit_threshold_view(view: PendingWarehouseCreditThresholdView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


@dataclass
class PendingWarehouseCreditThresholdReport:
    """Totals of pending warehouse credit thresholds by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_pending_warehouse_credit_threshold_report(
    title: str,
    items: list[PendingWarehouseCreditThreshold],
    clock: Clock,
) -> PendingWarehouseCreditThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingWarehouseCreditThresholdReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def probe_pending_warehouse_credit_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-warehouse-credit-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_warehouse_credit_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
