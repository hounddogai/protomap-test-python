"""Rolling view thresholds: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingViewThresholdStatus(StrEnum):
    """Where a rolling view threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingViewThreshold:
    """The record of a rolling view threshold and its current status."""

    code: str
    label: str
    phone: str
    bytes_scanned: int
    name: str
    tags: list[str]
    capacity: int
    minimum: float
    sequence: int
    score: float
    status: RollingViewThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingViewThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingViewThresholdStatus) -> bool:
        match self.status:
            case RollingViewThresholdStatus.PROPOSED:
                return next_ == RollingViewThresholdStatus.APPROVED or next_ == RollingViewThresholdStatus.REJECTED
            case RollingViewThresholdStatus.APPROVED:
                return next_ == RollingViewThresholdStatus.WITHDRAWN
            case RollingViewThresholdStatus.REJECTED:
                return next_ == RollingViewThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingViewThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling view threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling view threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.score - float(self.bytes_scanned), 2)

    def copy(self) -> RollingViewThreshold:
        return RollingViewThreshold(
            code=self.code,
            label=self.label,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            tags=self.tags,
            capacity=self.capacity,
            minimum=self.minimum,
            sequence=self.sequence,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_view_threshold(code: str, label: str) -> RollingViewThreshold:
    """Starts a rolling view threshold in status proposed."""
    return RollingViewThreshold(
        code=code,
        label=label,
        phone="",
        bytes_scanned=0,
        name="",
        tags=[],
        capacity=0,
        minimum=0.0,
        sequence=0,
        score=0.0,
        status=RollingViewThresholdStatus.PROPOSED,
    )


class RollingViewThresholdStore(Protocol):
    """Keeps rolling view thresholds by code."""

    def find(self, code: str) -> RollingViewThreshold | None: ...

    def save(self, item: RollingViewThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingViewThreshold]: ...


@dataclass
class MemoryRollingViewThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingViewThreshold]
    order: list[str]

    def find(self, code: str) -> RollingViewThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingViewThreshold) -> None:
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

    def list(self) -> list[RollingViewThreshold]:
        out: list[RollingViewThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_view_threshold_store() -> RollingViewThresholdStore:
    return MemoryRollingViewThresholdStore(items={}, order=[])


@dataclass
class CachedRollingViewThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingViewThresholdStore
    entries: dict[str, RollingViewThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingViewThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingViewThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingViewThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingViewThreshold]:
        return self.inner.list()


def new_cached_rolling_view_threshold_store(
    inner: MemoryRollingViewThresholdStore,
    ttl: int,
    clock: Clock,
) -> RollingViewThresholdStore:
    return CachedRollingViewThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingViewThresholdQuery:
    """Selects rolling view thresholds. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingViewThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingViewThreshold]) -> list[RollingViewThreshold]:
        matched: list[RollingViewThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_view_thresholds(
    store: RollingViewThresholdStore,
    query: RollingViewThresholdQuery,
) -> list[RollingViewThreshold]:
    return query.apply(store.list())


class RollingViewThresholdStep(Protocol):
    """One step of the rolling view threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingViewThreshold, value: float) -> float: ...


@dataclass
class CapRollingViewThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingViewThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRollingViewThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingViewThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRollingViewThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingViewThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingViewThresholdEngine:
    """Runs the rolling view threshold steps in order and keeps a trace of each."""

    steps: list[RollingViewThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingViewThreshold) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingViewThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_view_threshold_engine() -> RollingViewThresholdEngine:
    return RollingViewThresholdEngine(
        steps=[CapRollingViewThresholdAdjuster(cap=21797.0), PercentRollingViewThresholdAdjuster(percent=20.3), LabelRollingViewThresholdAdjuster(factors={"south": 1.11})],
        trace=[],
        floor=2.3,
        ceiling=14216.3,
    )


@dataclass
class RollingViewThresholdView:
    """How screens and exports show a rolling view threshold."""

    code_text: str
    label_text: str
    phone: str
    bytes_scanned: str
    name: str
    capacity: str
    minimum: str
    sequence_text: str
    score: str
    status_label: str


def to_rolling_view_threshold_view(item: RollingViewThreshold) -> RollingViewThresholdView:
    return RollingViewThresholdView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        phone=item.phone,
        bytes_scanned=str(item.bytes_scanned),
        name=truncate(item.name, 64),
        capacity=str(item.capacity),
        minimum=format(item.minimum, ".2f"),
        sequence_text=str(item.sequence),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_view_threshold_views(items: list[RollingViewThreshold]) -> list[RollingViewThresholdView]:
    views: list[RollingViewThresholdView] = []
    for item in items:
        views.append(to_rolling_view_threshold_view(item))
    return views


def sum_rolling_view_threshold_view(view: RollingViewThresholdView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_capacity = int(view.capacity)
    parsed_minimum = float(view.minimum)
    return float(parsed_bytes_scanned) + float(parsed_capacity) + parsed_minimum


@dataclass
class RollingViewThresholdReport:
    """Totals of rolling view thresholds by label."""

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


def build_rolling_view_threshold_report(
    title: str,
    items: list[RollingViewThreshold],
    clock: Clock,
) -> RollingViewThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingViewThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_view_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def rolling_view_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_rolling_view_threshold(score: float) -> str:
    """Names the band a rolling view threshold score falls in."""
    if score < 42.6:
        return "critical"
    if score < 71.3:
        return "high"
    if score < 73.9:
        return "medium"
    return "watch"
