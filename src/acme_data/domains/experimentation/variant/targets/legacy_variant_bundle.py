"""Legacy variant bundles: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyVariantBundleStatus(StrEnum):
    """Where a legacy variant bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyVariantBundle:
    """A legacy variant bundle. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    maximum: float
    label: str
    tags: list[str]
    freshness_hours: int
    batch_size: int
    pinned: bool
    sample_rate: float
    bytes_scanned: int
    status: LegacyVariantBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyVariantBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyVariantBundleStatus) -> bool:
        match self.status:
            case LegacyVariantBundleStatus.IDLE:
                match next_:
                    case LegacyVariantBundleStatus.STOPPED:
                        return True
                return False
            case LegacyVariantBundleStatus.WARMING:
                return next_ == LegacyVariantBundleStatus.READY or next_ == LegacyVariantBundleStatus.STOPPED
            case LegacyVariantBundleStatus.READY:
                return next_ == LegacyVariantBundleStatus.DRAINING
            case LegacyVariantBundleStatus.DRAINING:
                match next_:
                    case LegacyVariantBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyVariantBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy variant bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.batch_size) * self.maximum, 2)

    def copy(self) -> LegacyVariantBundle:
        return LegacyVariantBundle(
            code=self.code,
            name=self.name,
            discount=self.discount,
            maximum=self.maximum,
            label=self.label,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            batch_size=self.batch_size,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_variant_bundle(code: str, name: str) -> LegacyVariantBundle:
    """Starts a legacy variant bundle in status idle."""
    return LegacyVariantBundle(
        code=code,
        name=name,
        discount=0.0,
        maximum=0.0,
        label="",
        tags=[],
        freshness_hours=0,
        batch_size=0,
        pinned=False,
        sample_rate=0.0,
        bytes_scanned=0,
        status=LegacyVariantBundleStatus.IDLE,
    )


class LegacyVariantBundleStore(Protocol):
    """Keeps legacy variant bundles by code."""

    def find(self, code: str) -> LegacyVariantBundle | None: ...

    def save(self, item: LegacyVariantBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyVariantBundle]: ...


@dataclass
class MemoryLegacyVariantBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyVariantBundle]
    order: list[str]

    def find(self, code: str) -> LegacyVariantBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyVariantBundle) -> None:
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

    def list(self) -> list[LegacyVariantBundle]:
        out: list[LegacyVariantBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_variant_bundle_store() -> LegacyVariantBundleStore:
    return MemoryLegacyVariantBundleStore(items={}, order=[])


@dataclass
class CachedLegacyVariantBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyVariantBundleStore
    entries: dict[str, LegacyVariantBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyVariantBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyVariantBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyVariantBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyVariantBundle]:
        return self.inner.list()


def new_cached_legacy_variant_bundle_store(
    inner: MemoryLegacyVariantBundleStore,
    ttl: int,
    clock: Clock,
) -> LegacyVariantBundleStore:
    return CachedLegacyVariantBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyVariantBundleQuery:
    """Selects legacy variant bundles. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyVariantBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyVariantBundle]) -> list[LegacyVariantBundle]:
        matched: list[LegacyVariantBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_variant_bundles(
    store: LegacyVariantBundleStore,
    query: LegacyVariantBundleQuery,
) -> list[LegacyVariantBundle]:
    return query.apply(store.list())


@dataclass
class LegacyVariantBundleView:
    """How screens and exports show a legacy variant bundle."""

    code_text: str
    name: str
    discount: str
    maximum: str
    label: str
    freshness_hours_text: str
    batch_size: str
    pinned: str
    sample_rate_text: str
    bytes_scanned: str
    status_label: str


def to_legacy_variant_bundle_view(item: LegacyVariantBundle) -> LegacyVariantBundleView:
    return LegacyVariantBundleView(
        code_text=truncate(item.code, 120),
        name=item.name,
        discount=format(item.discount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        label=item.label,
        freshness_hours_text=str(item.freshness_hours),
        batch_size=str(item.batch_size),
        pinned=f"{item.pinned}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_variant_bundle_views(items: list[LegacyVariantBundle]) -> list[LegacyVariantBundleView]:
    views: list[LegacyVariantBundleView] = []
    for item in items:
        views.append(to_legacy_variant_bundle_view(item))
    return views


def sum_legacy_variant_bundle_view(view: LegacyVariantBundleView) -> float:
    parsed_discount = float(view.discount)
    parsed_maximum = float(view.maximum)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_discount + parsed_maximum + float(parsed_freshness_hours)


@dataclass
class LegacyVariantBundleReport:
    """Totals of legacy variant bundles by name."""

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


def build_legacy_variant_bundle_report(
    title: str,
    items: list[LegacyVariantBundle],
    clock: Clock,
) -> LegacyVariantBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyVariantBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_variant_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-variant-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_variant_bundle(score: float) -> str:
    """Names the band a legacy variant bundle score falls in."""
    if score < 20.1:
        return "medium"
    if score < 85.4:
        return "critical"
    if score < 88.4:
        return "ok"
    if score < 94.3:
        return "minimal"
    return "elevated"


def legacy_variant_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
