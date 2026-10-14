"""Capped variant bundles: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedVariantBundleStatus(StrEnum):
    """Where a capped variant bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedVariantBundle:
    """A capped variant bundle as the variant team keeps it."""

    code: str
    name: str
    retries: int
    title: str
    batch_size: int
    partition: str
    status: CappedVariantBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedVariantBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedVariantBundleStatus) -> bool:
        match self.status:
            case CappedVariantBundleStatus.PROPOSED:
                match next_:
                    case CappedVariantBundleStatus.APPROVED | CappedVariantBundleStatus.REJECTED:
                        return True
                return False
            case CappedVariantBundleStatus.APPROVED:
                return next_ == CappedVariantBundleStatus.REJECTED
            case CappedVariantBundleStatus.REJECTED:
                match next_:
                    case CappedVariantBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedVariantBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped variant bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.batch_size) * float(self.retries), 2)

    def copy(self) -> CappedVariantBundle:
        return CappedVariantBundle(
            code=self.code,
            name=self.name,
            retries=self.retries,
            title=self.title,
            batch_size=self.batch_size,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_variant_bundle(code: str, name: str) -> CappedVariantBundle:
    """Starts a capped variant bundle in status proposed."""
    return CappedVariantBundle(
        code=code,
        name=name,
        retries=0,
        title="",
        batch_size=0,
        partition="",
        status=CappedVariantBundleStatus.PROPOSED,
    )


class CappedVariantBundleStore(Protocol):
    """Keeps capped variant bundles by code."""

    def find(self, code: str) -> CappedVariantBundle | None: ...

    def save(self, item: CappedVariantBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedVariantBundle]: ...


@dataclass
class MemoryCappedVariantBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedVariantBundle]
    order: list[str]

    def find(self, code: str) -> CappedVariantBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedVariantBundle) -> None:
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

    def list(self) -> list[CappedVariantBundle]:
        out: list[CappedVariantBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_variant_bundle_store() -> CappedVariantBundleStore:
    return MemoryCappedVariantBundleStore(items={}, order=[])


@dataclass
class CachedCappedVariantBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedVariantBundleStore
    entries: dict[str, CappedVariantBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedVariantBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedVariantBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedVariantBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedVariantBundle]:
        return self.inner.list()


def new_cached_capped_variant_bundle_store(
    inner: MemoryCappedVariantBundleStore,
    ttl: int,
    clock: Clock,
) -> CappedVariantBundleStore:
    return CachedCappedVariantBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedVariantBundleQuery:
    """Selects capped variant bundles. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedVariantBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedVariantBundle]) -> list[CappedVariantBundle]:
        matched: list[CappedVariantBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_variant_bundles(
    store: CappedVariantBundleStore,
    query: CappedVariantBundleQuery,
) -> list[CappedVariantBundle]:
    return query.apply(store.list())


class CappedVariantBundleModifier(Protocol):
    """One step of the capped variant bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedVariantBundle, value: float) -> float: ...


@dataclass
class MinimumCappedVariantBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedVariantBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedVariantBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedVariantBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedVariantBundleBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: CappedVariantBundle, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class NameCappedVariantBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedVariantBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedVariantBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedVariantBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedVariantBundleEngine:
    """Runs the capped variant bundle steps in order and keeps a trace of each."""

    steps: list[CappedVariantBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedVariantBundle) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[CappedVariantBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_variant_bundle_engine() -> CappedVariantBundleEngine:
    return CappedVariantBundleEngine(
        steps=[MinimumCappedVariantBundleAdjuster(minimum=13.3), PercentCappedVariantBundleAdjuster(percent=-16.1), CappedVariantBundleBatchSizeOffsetAdjuster(weight=1.77), NameCappedVariantBundleAdjuster(factors={"west": 1.02}), TieredCappedVariantBundleAdjuster(bounds=[421.0, 4621.0, 7649.0], rates=[0.85, 1.0, 1.02])],
        trace=[],
        floor=3.7,
        ceiling=74912.1,
    )


@dataclass
class CappedVariantBundleView:
    """How screens and exports show a capped variant bundle."""

    code: str
    name: str
    retries_text: str
    title: str
    batch_size: str
    partition_text: str
    status_label: str


def to_capped_variant_bundle_view(item: CappedVariantBundle) -> CappedVariantBundleView:
    return CappedVariantBundleView(
        code=item.code,
        name=item.name,
        retries_text=str(item.retries),
        title=truncate(item.title, 64),
        batch_size=str(item.batch_size),
        partition_text=truncate(item.partition, 120),
        status_label=f"{item.status}".upper(),
    )


def to_capped_variant_bundle_views(items: list[CappedVariantBundle]) -> list[CappedVariantBundleView]:
    views: list[CappedVariantBundleView] = []
    for item in items:
        views.append(to_capped_variant_bundle_view(item))
    return views


def sum_capped_variant_bundle_view(view: CappedVariantBundleView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_retries) + float(parsed_batch_size)


@dataclass
class CappedVariantBundleReport:
    """Totals of capped variant bundles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_variant_bundle_report(
    title: str,
    items: list[CappedVariantBundle],
    clock: Clock,
) -> CappedVariantBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedVariantBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_variant_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_variant_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
