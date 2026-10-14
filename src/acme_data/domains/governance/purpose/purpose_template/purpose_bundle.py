"""Purpose bundles: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeBundleStatus(StrEnum):
    """Where a purpose bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeBundle:
    """One purpose bundle, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    updated_at: int
    ceiling: float
    status: PurposeBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeBundleStatus) -> bool:
        match self.status:
            case PurposeBundleStatus.OPEN:
                return next_ == PurposeBundleStatus.IN_REVIEW
            case PurposeBundleStatus.IN_REVIEW:
                match next_:
                    case PurposeBundleStatus.REOPENED:
                        return True
                return False
            case PurposeBundleStatus.RESOLVED:
                return next_ == PurposeBundleStatus.REOPENED or next_ == PurposeBundleStatus.ARCHIVED
            case PurposeBundleStatus.REOPENED:
                match next_:
                    case PurposeBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.updated_at) * float(self.row_count), 2)

    def copy(self) -> PurposeBundle:
        return PurposeBundle(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            updated_at=self.updated_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_bundle(code: str, title: str) -> PurposeBundle:
    """Starts a purpose bundle in status open."""
    return PurposeBundle(
        code=code,
        title=title,
        row_count=0,
        updated_at=0,
        ceiling=0.0,
        status=PurposeBundleStatus.OPEN,
    )


class PurposeBundleStore(Protocol):
    """Keeps purpose bundles by code."""

    def find(self, code: str) -> PurposeBundle | None: ...

    def save(self, item: PurposeBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeBundle]: ...


@dataclass
class MemoryPurposeBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeBundle]
    order: list[str]

    def find(self, code: str) -> PurposeBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeBundle) -> None:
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

    def list(self) -> list[PurposeBundle]:
        out: list[PurposeBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_bundle_store() -> PurposeBundleStore:
    return MemoryPurposeBundleStore(items={}, order=[])


@dataclass
class CachedPurposeBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeBundleStore
    entries: dict[str, PurposeBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeBundle]:
        return self.inner.list()


def new_cached_purpose_bundle_store(inner: MemoryPurposeBundleStore, ttl: int, clock: Clock) -> PurposeBundleStore:
    return CachedPurposeBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeBundleQuery:
    """Selects purpose bundles. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeBundle]) -> list[PurposeBundle]:
        matched: list[PurposeBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_bundles(store: PurposeBundleStore, query: PurposeBundleQuery) -> list[PurposeBundle]:
    return query.apply(store.list())


class PurposeBundleFactor(Protocol):
    """One step of the purpose bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeBundle, value: float) -> float: ...


@dataclass
class PurposeBundleCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: PurposeBundle, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TieredPurposeBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPurposeBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PurposeBundleEngine:
    """Runs the purpose bundle steps in order and keeps a trace of each."""

    steps: list[PurposeBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PurposeBundle) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[PurposeBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_purpose_bundle_engine() -> PurposeBundleEngine:
    return PurposeBundleEngine(
        steps=[PurposeBundleCeilingOffsetAdjuster(weight=1.06), TieredPurposeBundleAdjuster(bounds=[1969.0, 5381.0, 5855.0, 8094.0], rates=[0.9, 1.08, 1.07, 1.17]), CapPurposeBundleAdjuster(cap=32059.0)],
        trace=[],
        floor=3.7,
        ceiling=16738.0,
    )


@dataclass
class PurposeBundleView:
    """How screens and exports show a purpose bundle."""

    code: str
    title: str
    row_count: str
    updated_at: str
    ceiling: str
    status_label: str


def to_purpose_bundle_view(item: PurposeBundle) -> PurposeBundleView:
    return PurposeBundleView(
        code=item.code,
        title=item.title,
        row_count=str(item.row_count),
        updated_at=str(item.updated_at),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_bundle_views(items: list[PurposeBundle]) -> list[PurposeBundleView]:
    views: list[PurposeBundleView] = []
    for item in items:
        views.append(to_purpose_bundle_view(item))
    return views


def sum_purpose_bundle_view(view: PurposeBundleView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_updated_at = int(view.updated_at)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_row_count) + float(parsed_updated_at) + parsed_ceiling


@dataclass
class PurposeBundleReport:
    """Totals of purpose bundles by title."""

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


def build_purpose_bundle_report(title: str, items: list[PurposeBundle], clock: Clock) -> PurposeBundleReport:
    groups: dict[str, list[PurposeBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return PurposeBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_purpose_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def purpose_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
