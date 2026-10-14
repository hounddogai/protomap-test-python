"""Partition plan variances: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanVarianceStatus(StrEnum):
    """Where a partition plan variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanVariance:
    """A partition plan variance as the partition plan team keeps it."""

    code: str
    label: str
    feature_name: str
    locale: str
    revision: int
    drift: float
    expires_at: int
    category: str
    summary: str
    unit: str
    duration_minutes: int
    status: PartitionPlanVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanVarianceStatus) -> bool:
        match self.status:
            case PartitionPlanVarianceStatus.PROPOSED:
                return next_ == PartitionPlanVarianceStatus.APPROVED
            case PartitionPlanVarianceStatus.APPROVED:
                return next_ == PartitionPlanVarianceStatus.REJECTED or next_ == PartitionPlanVarianceStatus.WITHDRAWN
            case PartitionPlanVarianceStatus.REJECTED:
                match next_:
                    case PartitionPlanVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'partition plan variance'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.expires_at) * self.drift, 2)

    def copy(self) -> PartitionPlanVariance:
        return PartitionPlanVariance(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            locale=self.locale,
            revision=self.revision,
            drift=self.drift,
            expires_at=self.expires_at,
            category=self.category,
            summary=self.summary,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_partition_plan_variance(code: str, label: str) -> PartitionPlanVariance:
    """Starts a partition plan variance in status proposed."""
    return PartitionPlanVariance(
        code=code,
        label=label,
        feature_name="",
        locale="",
        revision=0,
        drift=0.0,
        expires_at=0,
        category="",
        summary="",
        unit="",
        duration_minutes=0,
        status=PartitionPlanVarianceStatus.PROPOSED,
    )


class PartitionPlanVarianceStore(Protocol):
    """Keeps partition plan variances by code."""

    def find(self, code: str) -> PartitionPlanVariance | None: ...

    def save(self, item: PartitionPlanVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanVariance]: ...


@dataclass
class MemoryPartitionPlanVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanVariance]
    order: list[str]

    def find(self, code: str) -> PartitionPlanVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanVariance) -> None:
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

    def list(self) -> list[PartitionPlanVariance]:
        out: list[PartitionPlanVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_variance_store() -> PartitionPlanVarianceStore:
    return MemoryPartitionPlanVarianceStore(items={}, order=[])


@dataclass
class CachedPartitionPlanVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanVarianceStore
    entries: dict[str, PartitionPlanVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanVariance]:
        return self.inner.list()


def new_cached_partition_plan_variance_store(
    inner: MemoryPartitionPlanVarianceStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanVarianceStore:
    return CachedPartitionPlanVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanVarianceQuery:
    """Selects partition plan variances. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanVariance]) -> list[PartitionPlanVariance]:
        matched: list[PartitionPlanVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_variances(
    store: PartitionPlanVarianceStore,
    query: PartitionPlanVarianceQuery,
) -> list[PartitionPlanVariance]:
    return query.apply(store.list())


class PartitionPlanVarianceModifier(Protocol):
    """One step of the partition plan variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanVariance, value: float) -> float: ...


@dataclass
class CapPartitionPlanVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PartitionPlanVarianceDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: PartitionPlanVariance, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredPartitionPlanVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPartitionPlanVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocalePartitionPlanVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PartitionPlanVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPartitionPlanVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PartitionPlanVarianceEngine:
    """Runs the partition plan variance steps in order and keeps a trace of each."""

    steps: list[PartitionPlanVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanVariance) -> float:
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

    def evaluate_all(self, items: list[PartitionPlanVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_variance_engine() -> PartitionPlanVarianceEngine:
    return PartitionPlanVarianceEngine(
        steps=[CapPartitionPlanVarianceAdjuster(cap=30288.0), PartitionPlanVarianceDriftOffsetAdjuster(weight=0.51), TieredPartitionPlanVarianceAdjuster(bounds=[7467.0, 9190.0, 9878.0, 9895.0], rates=[1.11, 1.01, 1.17, 1.14]), MinimumPartitionPlanVarianceAdjuster(minimum=3.2), LocalePartitionPlanVarianceAdjuster(factors={"south": 1.05}), RoundingPartitionPlanVarianceAdjuster(step=0.25)],
        trace=[],
        floor=2.2,
        ceiling=84177.6,
    )


@dataclass
class PartitionPlanVarianceView:
    """How screens and exports show a partition plan variance."""

    code: str
    label: str
    feature_name: str
    locale_text: str
    revision: str
    drift_text: str
    expires_at_text: str
    category: str
    summary: str
    unit_text: str
    duration_minutes_text: str
    status_label: str


def to_partition_plan_variance_view(item: PartitionPlanVariance) -> PartitionPlanVarianceView:
    return PartitionPlanVarianceView(
        code=truncate(item.code, 120),
        label=item.label,
        feature_name=item.feature_name,
        locale_text=item.locale,
        revision=str(item.revision),
        drift_text=format(item.drift, ".2f"),
        expires_at_text=str(item.expires_at),
        category=item.category,
        summary=item.summary,
        unit_text=truncate(item.unit, 40),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_variance_views(items: list[PartitionPlanVariance]) -> list[PartitionPlanVarianceView]:
    views: list[PartitionPlanVarianceView] = []
    for item in items:
        views.append(to_partition_plan_variance_view(item))
    return views


def sum_partition_plan_variance_view(view: PartitionPlanVarianceView) -> float:
    parsed_revision = int(view.revision)
    parsed_drift = float(view.drift_text)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_revision) + parsed_drift + float(parsed_expires_at)


@dataclass
class PartitionPlanVarianceReport:
    """Totals of partition plan variances by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_partition_plan_variance_report(
    title: str,
    items: list[PartitionPlanVariance],
    clock: Clock,
) -> PartitionPlanVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_partition_plan_variance(score: float) -> str:
    """Names the band a partition plan variance score falls in."""
    if score < 74.9:
        return "ok"
    if score < 75.2:
        return "low"
    return "elevated"


def normalize_partition_plan_variance_code(code: str) -> str:
    """Puts a partition plan variance code in its canonical PPV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPV-"):
        return clean
    return f"PPV-{clean.replace(' ', '-')}"
