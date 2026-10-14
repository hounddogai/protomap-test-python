"""Capped budget quotas: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.seasonal_cost_target.global_query_cost_estimate import (
    normalize_global_query_cost_estimate_code,
)
from acme_data.domains.costops.query_cost.seasonal_cost_target.seasonal_query_cost_threshold import (
    SeasonalQueryCostThreshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedBudgetQuotaStatus(StrEnum):
    """Where a capped budget quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedBudgetQuota:
    """One capped budget quota, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    bytes_scanned: int
    margin: float
    accuracy: float
    retries: int
    external_ref: str
    version: int
    status: CappedBudgetQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBudgetQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedBudgetQuotaStatus) -> bool:
        match self.status:
            case CappedBudgetQuotaStatus.PLANNED:
                return next_ == CappedBudgetQuotaStatus.COMPLETED
            case CappedBudgetQuotaStatus.SCHEDULED:
                return next_ == CappedBudgetQuotaStatus.CANCELLED
            case CappedBudgetQuotaStatus.IN_PROGRESS:
                match next_:
                    case CappedBudgetQuotaStatus.COMPLETED | CappedBudgetQuotaStatus.CANCELLED:
                        return True
                return False
            case CappedBudgetQuotaStatus.COMPLETED:
                match next_:
                    case CappedBudgetQuotaStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedBudgetQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped budget quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(self.margin - self.accuracy, 2)

    def copy(self) -> CappedBudgetQuota:
        return CappedBudgetQuota(
            code=self.code,
            name=self.name,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            margin=self.margin,
            accuracy=self.accuracy,
            retries=self.retries,
            external_ref=self.external_ref,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_budget_quota(code: str, name: str) -> CappedBudgetQuota:
    """Starts a capped budget quota in status planned."""
    return CappedBudgetQuota(
        code=code,
        name=name,
        region="",
        bytes_scanned=0,
        margin=0.0,
        accuracy=0.0,
        retries=0,
        external_ref="",
        version=0,
        status=CappedBudgetQuotaStatus.PLANNED,
    )


class CappedBudgetQuotaStore(Protocol):
    """Keeps capped budget quotas by code."""

    def find(self, code: str) -> CappedBudgetQuota | None: ...

    def save(self, item: CappedBudgetQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBudgetQuota]: ...


@dataclass
class MemoryCappedBudgetQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBudgetQuota]
    order: list[str]

    def find(self, code: str) -> CappedBudgetQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBudgetQuota) -> None:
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

    def list(self) -> list[CappedBudgetQuota]:
        out: list[CappedBudgetQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_budget_quota_store() -> CappedBudgetQuotaStore:
    return MemoryCappedBudgetQuotaStore(items={}, order=[])


@dataclass
class CachedCappedBudgetQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBudgetQuotaStore
    entries: dict[str, CappedBudgetQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBudgetQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBudgetQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBudgetQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBudgetQuota]:
        return self.inner.list()


def new_cached_capped_budget_quota_store(
    inner: MemoryCappedBudgetQuotaStore,
    ttl: int,
    clock: Clock,
) -> CappedBudgetQuotaStore:
    return CachedCappedBudgetQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedBudgetQuotaQuery:
    """Selects capped budget quotas. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBudgetQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBudgetQuota]) -> list[CappedBudgetQuota]:
        matched: list[CappedBudgetQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_budget_quotas(
    store: CappedBudgetQuotaStore,
    query: CappedBudgetQuotaQuery,
) -> list[CappedBudgetQuota]:
    return query.apply(store.list())


class CappedBudgetQuotaModifier(Protocol):
    """One step of the capped budget quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedBudgetQuota, value: float) -> float: ...


@dataclass
class CappedBudgetQuotaBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: CappedBudgetQuota, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumCappedBudgetQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedBudgetQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedBudgetQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedBudgetQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedBudgetQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedBudgetQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedBudgetQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedBudgetQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedBudgetQuotaEngine:
    """Runs the capped budget quota steps in order and keeps a trace of each."""

    steps: list[CappedBudgetQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedBudgetQuota) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedBudgetQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_budget_quota_engine(flags: Registry) -> CappedBudgetQuotaEngine:
    return CappedBudgetQuotaEngine(
        steps=[CappedBudgetQuotaBytesScannedOffsetAdjuster(weight=1.05), MinimumCappedBudgetQuotaAdjuster(minimum=0.8), PercentCappedBudgetQuotaAdjuster(percent=13.7), TieredCappedBudgetQuotaAdjuster(bounds=[5281.0, 5731.0, 8346.0], rates=[1.08, 1.09, 1.03]), FlaggedCappedBudgetQuotaAdjuster(flags=flags, flag="capped-budget-quota-global", percent=-8.8)],
        trace=[],
        floor=1.7,
        ceiling=18805.3,
    )


@dataclass
class CappedBudgetQuotaReport:
    """Totals of capped budget quotas by region."""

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


def build_capped_budget_quota_report(
    title: str,
    items: list[CappedBudgetQuota],
    clock: Clock,
) -> CappedBudgetQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedBudgetQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_budget_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_capped_budget_quota(score: float) -> str:
    """Names the band a capped budget quota score falls in."""
    if score < 10.6:
        return "high"
    if score < 31.7:
        return "watch"
    if score < 96.9:
        return "medium"
    return "minimal"


def probe_capped_budget_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-budget-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_budget_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_seasonal_query_cost_thresholds_for_quota(items: list[SeasonalQueryCostThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_budget_quotas_from_threshold(items: list[SeasonalQueryCostThreshold]) -> list[CappedBudgetQuota]:
    out: list[CappedBudgetQuota] = []
    for item in items:
        derived = new_capped_budget_quota(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_capped_budget_quota(item: CappedBudgetQuota) -> str:
    return normalize_global_query_cost_estimate_code(item.code)
