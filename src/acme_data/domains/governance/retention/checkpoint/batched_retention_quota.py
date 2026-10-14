"""Batched retention quotas: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedRetentionQuotaStatus(StrEnum):
    """Where a batched retention quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedRetentionQuota:
    """The record of a batched retention quota and its current status."""

    code: str
    label: str
    threshold: float
    model_id: str
    maximum: float
    attributes: dict[str, str]
    retries: int
    status: BatchedRetentionQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionQuotaStatus) -> bool:
        match self.status:
            case BatchedRetentionQuotaStatus.CREATED:
                return next_ == BatchedRetentionQuotaStatus.PUBLISHED
            case BatchedRetentionQuotaStatus.VALIDATED:
                return next_ == BatchedRetentionQuotaStatus.PUBLISHED or next_ == BatchedRetentionQuotaStatus.RETIRED
            case BatchedRetentionQuotaStatus.PUBLISHED:
                match next_:
                    case BatchedRetentionQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRetentionQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched retention quota'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(float(self.retries) * self.threshold, 2)

    def copy(self) -> BatchedRetentionQuota:
        return BatchedRetentionQuota(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            model_id=self.model_id,
            maximum=self.maximum,
            attributes=self.attributes,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_retention_quota(code: str, label: str) -> BatchedRetentionQuota:
    """Starts a batched retention quota in status created."""
    return BatchedRetentionQuota(
        code=code,
        label=label,
        threshold=0.0,
        model_id="",
        maximum=0.0,
        attributes={},
        retries=0,
        status=BatchedRetentionQuotaStatus.CREATED,
    )


class BatchedRetentionQuotaStore(Protocol):
    """Keeps batched retention quotas by code."""

    def find(self, code: str) -> BatchedRetentionQuota | None: ...

    def save(self, item: BatchedRetentionQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRetentionQuota]: ...


@dataclass
class MemoryBatchedRetentionQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRetentionQuota]
    order: list[str]

    def find(self, code: str) -> BatchedRetentionQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRetentionQuota) -> None:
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

    def list(self) -> list[BatchedRetentionQuota]:
        out: list[BatchedRetentionQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_retention_quota_store() -> BatchedRetentionQuotaStore:
    return MemoryBatchedRetentionQuotaStore(items={}, order=[])


@dataclass
class CachedBatchedRetentionQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRetentionQuotaStore
    entries: dict[str, BatchedRetentionQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRetentionQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRetentionQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRetentionQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRetentionQuota]:
        return self.inner.list()


def new_cached_batched_retention_quota_store(
    inner: MemoryBatchedRetentionQuotaStore,
    ttl: int,
    clock: Clock,
) -> BatchedRetentionQuotaStore:
    return CachedBatchedRetentionQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRetentionQuotaQuery:
    """Selects batched retention quotas. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRetentionQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRetentionQuota]) -> list[BatchedRetentionQuota]:
        matched: list[BatchedRetentionQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_retention_quotas(
    store: BatchedRetentionQuotaStore,
    query: BatchedRetentionQuotaQuery,
) -> list[BatchedRetentionQuota]:
    return query.apply(store.list())


class BatchedRetentionQuotaStep(Protocol):
    """One step of the batched retention quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRetentionQuota, value: float) -> float: ...


@dataclass
class LabelBatchedRetentionQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedRetentionQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedRetentionQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRetentionQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedRetentionQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRetentionQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedRetentionQuotaThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: BatchedRetentionQuota, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class FlaggedBatchedRetentionQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedRetentionQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedRetentionQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRetentionQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedRetentionQuotaEngine:
    """Runs the batched retention quota steps in order and keeps a trace of each."""

    steps: list[BatchedRetentionQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedRetentionQuota) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[BatchedRetentionQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_retention_quota_engine(flags: Registry) -> BatchedRetentionQuotaEngine:
    return BatchedRetentionQuotaEngine(
        steps=[LabelBatchedRetentionQuotaAdjuster(factors={"retail": 1.25, "east": 0.98, "south": 1.38}), RoundingBatchedRetentionQuotaAdjuster(step=0.25), TieredBatchedRetentionQuotaAdjuster(bounds=[2050.0, 6871.0, 7572.0], rates=[1.07, 0.9, 1.17]), BatchedRetentionQuotaThresholdOffsetAdjuster(weight=0.62), FlaggedBatchedRetentionQuotaAdjuster(flags=flags, flag="batched-retention-quota-legacy", percent=4.4), CapBatchedRetentionQuotaAdjuster(cap=6157.0)],
        trace=[],
        floor=2.1,
        ceiling=78307.3,
    )


@dataclass
class BatchedRetentionQuotaView:
    """How screens and exports show a batched retention quota."""

    code_text: str
    label: str
    threshold_text: str
    model_id: str
    maximum: str
    retries_text: str
    status_label: str


def to_batched_retention_quota_view(item: BatchedRetentionQuota) -> BatchedRetentionQuotaView:
    return BatchedRetentionQuotaView(
        code_text=item.code,
        label=truncate(item.label, 120),
        threshold_text=format(item.threshold, ".2f"),
        model_id=truncate(item.model_id, 64),
        maximum=format(item.maximum, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_batched_retention_quota_views(items: list[BatchedRetentionQuota]) -> list[BatchedRetentionQuotaView]:
    views: list[BatchedRetentionQuotaView] = []
    for item in items:
        views.append(to_batched_retention_quota_view(item))
    return views


def sum_batched_retention_quota_view(view: BatchedRetentionQuotaView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_maximum = float(view.maximum)
    parsed_retries = int(view.retries_text)
    return parsed_threshold + parsed_maximum + float(parsed_retries)


@dataclass
class BatchedRetentionQuotaReport:
    """Totals of batched retention quotas by label."""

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


def build_batched_retention_quota_report(
    title: str,
    items: list[BatchedRetentionQuota],
    clock: Clock,
) -> BatchedRetentionQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedRetentionQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_retention_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46416.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46416.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_retention_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_retention_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_batched_retention_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
