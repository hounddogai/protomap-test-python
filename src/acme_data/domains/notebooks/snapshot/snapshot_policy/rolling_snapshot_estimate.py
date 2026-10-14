"""Rolling snapshot estimates: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingSnapshotEstimateStatus(StrEnum):
    """Where a rolling snapshot estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingSnapshotEstimate:
    """One rolling snapshot estimate, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    attempts: int
    bytes_scanned: int
    limit: int
    quantity: int
    revision: int
    model_id: str
    sample_rate: float
    status: RollingSnapshotEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSnapshotEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingSnapshotEstimateStatus) -> bool:
        match self.status:
            case RollingSnapshotEstimateStatus.CREATED:
                return next_ == RollingSnapshotEstimateStatus.PUBLISHED
            case RollingSnapshotEstimateStatus.VALIDATED:
                match next_:
                    case RollingSnapshotEstimateStatus.PUBLISHED | RollingSnapshotEstimateStatus.RETIRED:
                        return True
                return False
            case RollingSnapshotEstimateStatus.PUBLISHED:
                return next_ == RollingSnapshotEstimateStatus.RETIRED
        return False

    def move_to(self, next_: RollingSnapshotEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling snapshot estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.limit) * float(self.bytes_scanned), 2)

    def copy(self) -> RollingSnapshotEstimate:
        return RollingSnapshotEstimate(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            attempts=self.attempts,
            bytes_scanned=self.bytes_scanned,
            limit=self.limit,
            quantity=self.quantity,
            revision=self.revision,
            model_id=self.model_id,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_snapshot_estimate(code: str, label: str) -> RollingSnapshotEstimate:
    """Starts a rolling snapshot estimate in status created."""
    return RollingSnapshotEstimate(
        code=code,
        label=label,
        maximum=0.0,
        attempts=0,
        bytes_scanned=0,
        limit=0,
        quantity=0,
        revision=0,
        model_id="",
        sample_rate=0.0,
        status=RollingSnapshotEstimateStatus.CREATED,
    )


class RollingSnapshotEstimateStore(Protocol):
    """Keeps rolling snapshot estimates by code."""

    def find(self, code: str) -> RollingSnapshotEstimate | None: ...

    def save(self, item: RollingSnapshotEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSnapshotEstimate]: ...


@dataclass
class MemoryRollingSnapshotEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSnapshotEstimate]
    order: list[str]

    def find(self, code: str) -> RollingSnapshotEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSnapshotEstimate) -> None:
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

    def list(self) -> list[RollingSnapshotEstimate]:
        out: list[RollingSnapshotEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_snapshot_estimate_store() -> RollingSnapshotEstimateStore:
    return MemoryRollingSnapshotEstimateStore(items={}, order=[])


@dataclass
class CachedRollingSnapshotEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSnapshotEstimateStore
    entries: dict[str, RollingSnapshotEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSnapshotEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSnapshotEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSnapshotEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSnapshotEstimate]:
        return self.inner.list()


def new_cached_rolling_snapshot_estimate_store(
    inner: MemoryRollingSnapshotEstimateStore,
    ttl: int,
    clock: Clock,
) -> RollingSnapshotEstimateStore:
    return CachedRollingSnapshotEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSnapshotEstimateQuery:
    """Selects rolling snapshot estimates. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSnapshotEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSnapshotEstimate]) -> list[RollingSnapshotEstimate]:
        matched: list[RollingSnapshotEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_snapshot_estimates(
    store: RollingSnapshotEstimateStore,
    query: RollingSnapshotEstimateQuery,
) -> list[RollingSnapshotEstimate]:
    return query.apply(store.list())


class RollingSnapshotEstimateAdjuster(Protocol):
    """One step of the rolling snapshot estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSnapshotEstimate, value: float) -> float: ...


@dataclass
class MinimumRollingSnapshotEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingSnapshotEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelRollingSnapshotEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingSnapshotEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingSnapshotEstimateLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: RollingSnapshotEstimate, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentRollingSnapshotEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingSnapshotEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingSnapshotEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingSnapshotEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingSnapshotEstimateEngine:
    """Runs the rolling snapshot estimate steps in order and keeps a trace of each."""

    steps: list[RollingSnapshotEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingSnapshotEstimate) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RollingSnapshotEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_snapshot_estimate_engine() -> RollingSnapshotEstimateEngine:
    return RollingSnapshotEstimateEngine(
        steps=[MinimumRollingSnapshotEstimateAdjuster(minimum=38.7), LabelRollingSnapshotEstimateAdjuster(factors={"west": 0.85}), RollingSnapshotEstimateLimitOffsetAdjuster(weight=1.94), PercentRollingSnapshotEstimateAdjuster(percent=-12.0), TieredRollingSnapshotEstimateAdjuster(bounds=[2486.0, 5789.0, 9508.0], rates=[0.97, 1.02, 1.09])],
        trace=[],
        floor=2.2,
        ceiling=14502.8,
    )


@dataclass
class RollingSnapshotEstimateView:
    """How screens and exports show a rolling snapshot estimate."""

    code: str
    label: str
    maximum_text: str
    attempts: str
    bytes_scanned_text: str
    limit: str
    quantity: str
    revision: str
    model_id_text: str
    sample_rate: str
    status_label: str


def to_rolling_snapshot_estimate_view(item: RollingSnapshotEstimate) -> RollingSnapshotEstimateView:
    return RollingSnapshotEstimateView(
        code=item.code,
        label=item.label,
        maximum_text=format(item.maximum, ".2f"),
        attempts=str(item.attempts),
        bytes_scanned_text=str(item.bytes_scanned),
        limit=str(item.limit),
        quantity=str(item.quantity),
        revision=str(item.revision),
        model_id_text=item.model_id,
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_snapshot_estimate_views(items: list[RollingSnapshotEstimate]) -> list[RollingSnapshotEstimateView]:
    views: list[RollingSnapshotEstimateView] = []
    for item in items:
        views.append(to_rolling_snapshot_estimate_view(item))
    return views


def sum_rolling_snapshot_estimate_view(view: RollingSnapshotEstimateView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_attempts = int(view.attempts)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_maximum + float(parsed_attempts) + float(parsed_bytes_scanned)


@dataclass
class RollingSnapshotEstimateReport:
    """Totals of rolling snapshot estimates by label."""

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


def build_rolling_snapshot_estimate_report(
    title: str,
    items: list[RollingSnapshotEstimate],
    clock: Clock,
) -> RollingSnapshotEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingSnapshotEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_snapshot_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_snapshot_estimate(score: float) -> str:
    """Names the band a rolling snapshot estimate score falls in."""
    if score < 37.1:
        return "ok"
    if score < 49.1:
        return "elevated"
    if score < 84.6:
        return "medium"
    return "high"
