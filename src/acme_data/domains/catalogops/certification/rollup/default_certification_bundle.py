"""Default certification bundles: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultCertificationBundleStatus(StrEnum):
    """Where a default certification bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultCertificationBundle:
    """A default certification bundle. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    summary: str
    freshness_hours: int
    floor_value: float
    label: str
    status: DefaultCertificationBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCertificationBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultCertificationBundleStatus) -> bool:
        match self.status:
            case DefaultCertificationBundleStatus.OPEN:
                return next_ == DefaultCertificationBundleStatus.RESOLVED
            case DefaultCertificationBundleStatus.IN_REVIEW:
                return next_ == DefaultCertificationBundleStatus.ARCHIVED
            case DefaultCertificationBundleStatus.RESOLVED:
                return next_ == DefaultCertificationBundleStatus.ARCHIVED
            case DefaultCertificationBundleStatus.REOPENED:
                match next_:
                    case DefaultCertificationBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCertificationBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default certification bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.quantity) + float(self.freshness_hours), 2)

    def copy(self) -> DefaultCertificationBundle:
        return DefaultCertificationBundle(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            summary=self.summary,
            freshness_hours=self.freshness_hours,
            floor_value=self.floor_value,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_certification_bundle(code: str, title: str) -> DefaultCertificationBundle:
    """Starts a default certification bundle in status open."""
    return DefaultCertificationBundle(
        code=code,
        title=title,
        quantity=0,
        summary="",
        freshness_hours=0,
        floor_value=0.0,
        label="",
        status=DefaultCertificationBundleStatus.OPEN,
    )


class DefaultCertificationBundleStore(Protocol):
    """Keeps default certification bundles by code."""

    def find(self, code: str) -> DefaultCertificationBundle | None: ...

    def save(self, item: DefaultCertificationBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCertificationBundle]: ...


@dataclass
class MemoryDefaultCertificationBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCertificationBundle]
    order: list[str]

    def find(self, code: str) -> DefaultCertificationBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCertificationBundle) -> None:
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

    def list(self) -> list[DefaultCertificationBundle]:
        out: list[DefaultCertificationBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_certification_bundle_store() -> DefaultCertificationBundleStore:
    return MemoryDefaultCertificationBundleStore(items={}, order=[])


@dataclass
class CachedDefaultCertificationBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCertificationBundleStore
    entries: dict[str, DefaultCertificationBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCertificationBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCertificationBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCertificationBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCertificationBundle]:
        return self.inner.list()


def new_cached_default_certification_bundle_store(
    inner: MemoryDefaultCertificationBundleStore,
    ttl: int,
    clock: Clock,
) -> DefaultCertificationBundleStore:
    return CachedDefaultCertificationBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCertificationBundleQuery:
    """Selects default certification bundles. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCertificationBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCertificationBundle]) -> list[DefaultCertificationBundle]:
        matched: list[DefaultCertificationBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_certification_bundles(
    store: DefaultCertificationBundleStore,
    query: DefaultCertificationBundleQuery,
) -> list[DefaultCertificationBundle]:
    return query.apply(store.list())


class DefaultCertificationBundleModifier(Protocol):
    """One step of the default certification bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCertificationBundle, value: float) -> float: ...


@dataclass
class DefaultCertificationBundleFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: DefaultCertificationBundle, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TieredDefaultCertificationBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCertificationBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultCertificationBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCertificationBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCertificationBundleEngine:
    """Runs the default certification bundle steps in order and keeps a trace of each."""

    steps: list[DefaultCertificationBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultCertificationBundle) -> float:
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

    def evaluate_all(self, items: list[DefaultCertificationBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_certification_bundle_engine() -> DefaultCertificationBundleEngine:
    return DefaultCertificationBundleEngine(
        steps=[DefaultCertificationBundleFloorValueOffsetAdjuster(weight=0.63), TieredDefaultCertificationBundleAdjuster(bounds=[1996.0, 4668.0, 6239.0], rates=[1.09, 1.01, 0.99]), PercentDefaultCertificationBundleAdjuster(percent=0.2)],
        trace=[],
        floor=2.2,
        ceiling=48268.7,
    )


@dataclass
class DefaultCertificationBundleView:
    """How screens and exports show a default certification bundle."""

    code: str
    title_text: str
    quantity: str
    summary: str
    freshness_hours: str
    floor_value: str
    label_text: str
    status_label: str


def to_default_certification_bundle_view(item: DefaultCertificationBundle) -> DefaultCertificationBundleView:
    return DefaultCertificationBundleView(
        code=item.code,
        title_text=item.title,
        quantity=str(item.quantity),
        summary=truncate(item.summary, 40),
        freshness_hours=str(item.freshness_hours),
        floor_value=format(item.floor_value, ".2f"),
        label_text=truncate(item.label, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_certification_bundle_views(
    items: list[DefaultCertificationBundle],
) -> list[DefaultCertificationBundleView]:
    views: list[DefaultCertificationBundleView] = []
    for item in items:
        views.append(to_default_certification_bundle_view(item))
    return views


def sum_default_certification_bundle_view(view: DefaultCertificationBundleView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_quantity) + float(parsed_freshness_hours) + parsed_floor_value


@dataclass
class DefaultCertificationBundleReport:
    """Totals of default certification bundles by title."""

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


def build_default_certification_bundle_report(
    title: str,
    items: list[DefaultCertificationBundle],
    clock: Clock,
) -> DefaultCertificationBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultCertificationBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_certification_bundle_code(code: str) -> str:
    """Puts a default certification bundle code in its canonical DCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCB-"):
        return clean
    return f"DCB-{clean.replace(' ', '-')}"


def default_certification_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
