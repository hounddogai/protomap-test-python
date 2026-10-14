"""Lenient query cost notices: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientQueryCostNoticeStatus(StrEnum):
    """Where a lenient query cost notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientQueryCostNotice:
    """One lenient query cost notice, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    ends_at: int
    capacity: int
    null_ratio: float
    discount: float
    title: str
    version: int
    window_days: int
    name: str
    status: LenientQueryCostNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQueryCostNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientQueryCostNoticeStatus) -> bool:
        match self.status:
            case LenientQueryCostNoticeStatus.PROPOSED:
                return next_ == LenientQueryCostNoticeStatus.REJECTED
            case LenientQueryCostNoticeStatus.APPROVED:
                match next_:
                    case LenientQueryCostNoticeStatus.REJECTED | LenientQueryCostNoticeStatus.WITHDRAWN:
                        return True
                return False
            case LenientQueryCostNoticeStatus.REJECTED:
                return next_ == LenientQueryCostNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientQueryCostNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient query cost notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.window_days) - float(self.capacity), 2)

    def copy(self) -> LenientQueryCostNotice:
        return LenientQueryCostNotice(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            ends_at=self.ends_at,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            discount=self.discount,
            title=self.title,
            version=self.version,
            window_days=self.window_days,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_query_cost_notice(code: str, label: str) -> LenientQueryCostNotice:
    """Starts a lenient query cost notice in status proposed."""
    return LenientQueryCostNotice(
        code=code,
        label=label,
        floor_value=0.0,
        ends_at=0,
        capacity=0,
        null_ratio=0.0,
        discount=0.0,
        title="",
        version=0,
        window_days=0,
        name="",
        status=LenientQueryCostNoticeStatus.PROPOSED,
    )


class LenientQueryCostNoticeStore(Protocol):
    """Keeps lenient query cost notices by code."""

    def find(self, code: str) -> LenientQueryCostNotice | None: ...

    def save(self, item: LenientQueryCostNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientQueryCostNotice]: ...


@dataclass
class MemoryLenientQueryCostNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientQueryCostNotice]
    order: list[str]

    def find(self, code: str) -> LenientQueryCostNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientQueryCostNotice) -> None:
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

    def list(self) -> list[LenientQueryCostNotice]:
        out: list[LenientQueryCostNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_query_cost_notice_store() -> LenientQueryCostNoticeStore:
    return MemoryLenientQueryCostNoticeStore(items={}, order=[])


@dataclass
class CachedLenientQueryCostNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientQueryCostNoticeStore
    entries: dict[str, LenientQueryCostNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientQueryCostNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientQueryCostNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientQueryCostNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientQueryCostNotice]:
        return self.inner.list()


def new_cached_lenient_query_cost_notice_store(
    inner: MemoryLenientQueryCostNoticeStore,
    ttl: int,
    clock: Clock,
) -> LenientQueryCostNoticeStore:
    return CachedLenientQueryCostNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientQueryCostNoticeQuery:
    """Selects lenient query cost notices. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientQueryCostNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientQueryCostNotice]) -> list[LenientQueryCostNotice]:
        matched: list[LenientQueryCostNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_query_cost_notices(
    store: LenientQueryCostNoticeStore,
    query: LenientQueryCostNoticeQuery,
) -> list[LenientQueryCostNotice]:
    return query.apply(store.list())


class LenientQueryCostNoticeModifier(Protocol):
    """One step of the lenient query cost notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientQueryCostNotice, value: float) -> float: ...


@dataclass
class LenientQueryCostNoticeWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: LenientQueryCostNotice, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedLenientQueryCostNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientQueryCostNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelLenientQueryCostNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientQueryCostNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientQueryCostNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientQueryCostNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientQueryCostNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientQueryCostNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientQueryCostNoticeEngine:
    """Runs the lenient query cost notice steps in order and keeps a trace of each."""

    steps: list[LenientQueryCostNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientQueryCostNotice) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientQueryCostNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_query_cost_notice_engine(flags: Registry) -> LenientQueryCostNoticeEngine:
    return LenientQueryCostNoticeEngine(
        steps=[LenientQueryCostNoticeWindowDaysOffsetAdjuster(weight=0.44), FlaggedLenientQueryCostNoticeAdjuster(flags=flags, flag="lenient-query-cost-notice-capped", percent=-6.3), LabelLenientQueryCostNoticeAdjuster(factors={"central": 1.34}), RoundingLenientQueryCostNoticeAdjuster(step=5.0), MinimumLenientQueryCostNoticeAdjuster(minimum=4.2)],
        trace=[],
        floor=4.4,
        ceiling=9854.1,
    )


@dataclass
class LenientQueryCostNoticeReport:
    """Totals of lenient query cost notices by label."""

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


def build_lenient_query_cost_notice_report(
    title: str,
    items: list[LenientQueryCostNotice],
    clock: Clock,
) -> LenientQueryCostNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientQueryCostNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_query_cost_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_query_cost_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
