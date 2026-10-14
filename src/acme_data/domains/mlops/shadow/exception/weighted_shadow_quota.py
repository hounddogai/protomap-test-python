"""Weighted shadow quotas: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.manifests.training_run_group import training_run_group_weight
from acme_data.domains.mlops.training_run.manifests.training_run_schedule import TrainingRunSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedShadowQuotaStatus(StrEnum):
    """Where a weighted shadow quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedShadowQuota:
    """A weighted shadow quota. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    timezone: str
    phone: str
    visible: bool
    status: WeightedShadowQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowQuotaStatus) -> bool:
        match self.status:
            case WeightedShadowQuotaStatus.PROPOSED:
                match next_:
                    case WeightedShadowQuotaStatus.APPROVED | WeightedShadowQuotaStatus.WITHDRAWN:
                        return True
                return False
            case WeightedShadowQuotaStatus.APPROVED:
                return next_ == WeightedShadowQuotaStatus.REJECTED or next_ == WeightedShadowQuotaStatus.WITHDRAWN
            case WeightedShadowQuotaStatus.REJECTED:
                match next_:
                    case WeightedShadowQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedShadowQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> WeightedShadowQuota:
        return WeightedShadowQuota(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            timezone=self.timezone,
            phone=self.phone,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_shadow_quota(code: str, title: str) -> WeightedShadowQuota:
    """Starts a weighted shadow quota in status proposed."""
    return WeightedShadowQuota(
        code=code,
        title=title,
        quantity=0,
        timezone="",
        phone="",
        visible=False,
        status=WeightedShadowQuotaStatus.PROPOSED,
    )


class WeightedShadowQuotaStore(Protocol):
    """Keeps weighted shadow quotas by code."""

    def find(self, code: str) -> WeightedShadowQuota | None: ...

    def save(self, item: WeightedShadowQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedShadowQuota]: ...


@dataclass
class MemoryWeightedShadowQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedShadowQuota]
    order: list[str]

    def find(self, code: str) -> WeightedShadowQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedShadowQuota) -> None:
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

    def list(self) -> list[WeightedShadowQuota]:
        out: list[WeightedShadowQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_shadow_quota_store() -> WeightedShadowQuotaStore:
    return MemoryWeightedShadowQuotaStore(items={}, order=[])


@dataclass
class CachedWeightedShadowQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedShadowQuotaStore
    entries: dict[str, WeightedShadowQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedShadowQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedShadowQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedShadowQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedShadowQuota]:
        return self.inner.list()


def new_cached_weighted_shadow_quota_store(
    inner: MemoryWeightedShadowQuotaStore,
    ttl: int,
    clock: Clock,
) -> WeightedShadowQuotaStore:
    return CachedWeightedShadowQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedShadowQuotaQuery:
    """Selects weighted shadow quotas. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedShadowQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedShadowQuota]) -> list[WeightedShadowQuota]:
        matched: list[WeightedShadowQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_shadow_quotas(
    store: WeightedShadowQuotaStore,
    query: WeightedShadowQuotaQuery,
) -> list[WeightedShadowQuota]:
    return query.apply(store.list())


class WeightedShadowQuotaAdjuster(Protocol):
    """One step of the weighted shadow quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedShadowQuota, value: float) -> float: ...


@dataclass
class PercentWeightedShadowQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedShadowQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedShadowQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedShadowQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedShadowQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedShadowQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleWeightedShadowQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedShadowQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedShadowQuotaQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedShadowQuota, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class WeightedShadowQuotaEngine:
    """Runs the weighted shadow quota steps in order and keeps a trace of each."""

    steps: list[WeightedShadowQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedShadowQuota) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedShadowQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_shadow_quota_engine() -> WeightedShadowQuotaEngine:
    return WeightedShadowQuotaEngine(
        steps=[PercentWeightedShadowQuotaAdjuster(percent=-10.3), CapWeightedShadowQuotaAdjuster(cap=19913.0), RoundingWeightedShadowQuotaAdjuster(step=0.5), TitleWeightedShadowQuotaAdjuster(factors={"north": 0.82, "south": 0.82, "retail": 1.09}), WeightedShadowQuotaQuantityOffsetAdjuster(weight=0.62)],
        trace=[],
        floor=4.0,
        ceiling=81719.5,
    )


@dataclass
class WeightedShadowQuotaReport:
    """Totals of weighted shadow quotas by title."""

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


def build_weighted_shadow_quota_report(
    title: str,
    items: list[WeightedShadowQuota],
    clock: Clock,
) -> WeightedShadowQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedShadowQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_shadow_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_weighted_shadow_quota_code(code: str) -> str:
    """Puts a weighted shadow quota code in its canonical WSQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSQ-"):
        return clean
    return f"WSQ-{clean.replace(' ', '-')}"


def weighted_shadow_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_training_run_schedules_for_quota(items: list[TrainingRunSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_weighted_shadow_quotas_from_schedule(items: list[TrainingRunSchedule]) -> list[WeightedShadowQuota]:
    out: list[WeightedShadowQuota] = []
    for item in items:
        derived = new_weighted_shadow_quota(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_weighted_shadow_quota(item: WeightedShadowQuota) -> float:
    return training_run_group_weight(2, True)
