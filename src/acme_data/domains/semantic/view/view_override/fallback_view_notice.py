"""Fallback view notices: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.mapping.tiered_view_mapping import tiered_view_mapping_weight
from acme_data.domains.semantic.view.mapping.weighted_view_assignment import WeightedViewAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackViewNoticeStatus(StrEnum):
    """Where a fallback view notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackViewNotice:
    """The record of a fallback view notice and its current status."""

    code: str
    name: str
    currency: str
    checksum: str
    threshold: float
    capacity: int
    sample_rate: float
    unit: str
    revision: int
    visible: bool
    status: FallbackViewNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackViewNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackViewNoticeStatus) -> bool:
        match self.status:
            case FallbackViewNoticeStatus.OPEN:
                match next_:
                    case FallbackViewNoticeStatus.IN_REVIEW | FallbackViewNoticeStatus.RESOLVED:
                        return True
                return False
            case FallbackViewNoticeStatus.IN_REVIEW:
                return next_ == FallbackViewNoticeStatus.REOPENED
            case FallbackViewNoticeStatus.RESOLVED:
                match next_:
                    case FallbackViewNoticeStatus.REOPENED:
                        return True
                return False
            case FallbackViewNoticeStatus.REOPENED:
                match next_:
                    case FallbackViewNoticeStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackViewNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback view notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(self.sample_rate - float(self.capacity), 2)

    def copy(self) -> FallbackViewNotice:
        return FallbackViewNotice(
            code=self.code,
            name=self.name,
            currency=self.currency,
            checksum=self.checksum,
            threshold=self.threshold,
            capacity=self.capacity,
            sample_rate=self.sample_rate,
            unit=self.unit,
            revision=self.revision,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_view_notice(code: str, name: str) -> FallbackViewNotice:
    """Starts a fallback view notice in status open."""
    return FallbackViewNotice(
        code=code,
        name=name,
        currency="",
        checksum="",
        threshold=0.0,
        capacity=0,
        sample_rate=0.0,
        unit="",
        revision=0,
        visible=False,
        status=FallbackViewNoticeStatus.OPEN,
    )


class FallbackViewNoticeStore(Protocol):
    """Keeps fallback view notices by code."""

    def find(self, code: str) -> FallbackViewNotice | None: ...

    def save(self, item: FallbackViewNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackViewNotice]: ...


@dataclass
class MemoryFallbackViewNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackViewNotice]
    order: list[str]

    def find(self, code: str) -> FallbackViewNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackViewNotice) -> None:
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

    def list(self) -> list[FallbackViewNotice]:
        out: list[FallbackViewNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_view_notice_store() -> FallbackViewNoticeStore:
    return MemoryFallbackViewNoticeStore(items={}, order=[])


@dataclass
class CachedFallbackViewNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackViewNoticeStore
    entries: dict[str, FallbackViewNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackViewNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackViewNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackViewNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackViewNotice]:
        return self.inner.list()


def new_cached_fallback_view_notice_store(
    inner: MemoryFallbackViewNoticeStore,
    ttl: int,
    clock: Clock,
) -> FallbackViewNoticeStore:
    return CachedFallbackViewNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackViewNoticeQuery:
    """Selects fallback view notices. Empty fields match all."""

    unit: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackViewNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackViewNotice]) -> list[FallbackViewNotice]:
        matched: list[FallbackViewNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_view_notices(
    store: FallbackViewNoticeStore,
    query: FallbackViewNoticeQuery,
) -> list[FallbackViewNotice]:
    return query.apply(store.list())


class FallbackViewNoticeFactor(Protocol):
    """One step of the fallback view notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackViewNotice, value: float) -> float: ...


@dataclass
class RoundingFallbackViewNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackViewNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackViewNoticeRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: FallbackViewNotice, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class TieredFallbackViewNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackViewNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackViewNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackViewNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackViewNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackViewNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackViewNoticeEngine:
    """Runs the fallback view notice steps in order and keeps a trace of each."""

    steps: list[FallbackViewNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackViewNotice) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[FallbackViewNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_view_notice_engine(flags: Registry) -> FallbackViewNoticeEngine:
    return FallbackViewNoticeEngine(
        steps=[RoundingFallbackViewNoticeAdjuster(step=0.5), FallbackViewNoticeRevisionOffsetAdjuster(weight=1.86), TieredFallbackViewNoticeAdjuster(bounds=[4221.0, 9479.0, 9492.0], rates=[0.93, 0.81, 1.02]), CapFallbackViewNoticeAdjuster(cap=25051.0), FlaggedFallbackViewNoticeAdjuster(flags=flags, flag="fallback-view-notice-primary", percent=-7.9)],
        trace=[],
        floor=3.8,
        ceiling=23838.6,
    )


@dataclass
class FallbackViewNoticeReport:
    """Totals of fallback view notices by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_fallback_view_notice_report(
    title: str,
    items: list[FallbackViewNotice],
    clock: Clock,
) -> FallbackViewNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackViewNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_fallback_view_notice(score: float) -> str:
    """Names the band a fallback view notice score falls in."""
    if score < 46.5:
        return "elevated"
    if score < 62.0:
        return "minimal"
    if score < 93.6:
        return "high"
    return "medium"


def normalize_fallback_view_notice_code(code: str) -> str:
    """Puts a fallback view notice code in its canonical FVN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVN-"):
        return clean
    return f"FVN-{clean.replace(' ', '-')}"


def fallback_view_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_view_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_view_assignments_for_notice(items: list[WeightedViewAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_fallback_view_notices_from_assignment(items: list[WeightedViewAssignment]) -> list[FallbackViewNotice]:
    out: list[FallbackViewNotice] = []
    for item in items:
        derived = new_fallback_view_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_fallback_view_notice(item: FallbackViewNotice) -> float:
    return tiered_view_mapping_weight(9, True)
