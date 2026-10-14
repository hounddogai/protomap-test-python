"""Manual retention preferences: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualRetentionPreferenceStatus(StrEnum):
    """Where a manual retention preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualRetentionPreference:
    """One manual retention preference, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    reviewer: str
    channel: str
    accuracy: float
    created_at: int
    status: ManualRetentionPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRetentionPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualRetentionPreferenceStatus) -> bool:
        match self.status:
            case ManualRetentionPreferenceStatus.IDLE:
                return next_ == ManualRetentionPreferenceStatus.DRAINING
            case ManualRetentionPreferenceStatus.WARMING:
                return next_ == ManualRetentionPreferenceStatus.READY or next_ == ManualRetentionPreferenceStatus.DRAINING
            case ManualRetentionPreferenceStatus.READY:
                match next_:
                    case ManualRetentionPreferenceStatus.DRAINING | ManualRetentionPreferenceStatus.STOPPED:
                        return True
                return False
            case ManualRetentionPreferenceStatus.DRAINING:
                return next_ == ManualRetentionPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: ManualRetentionPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual retention preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.created_at) - self.accuracy, 2)

    def copy(self) -> ManualRetentionPreference:
        return ManualRetentionPreference(
            code=self.code,
            label=self.label,
            phone=self.phone,
            reviewer=self.reviewer,
            channel=self.channel,
            accuracy=self.accuracy,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_retention_preference(code: str, label: str) -> ManualRetentionPreference:
    """Starts a manual retention preference in status idle."""
    return ManualRetentionPreference(
        code=code,
        label=label,
        phone="",
        reviewer="",
        channel="",
        accuracy=0.0,
        created_at=0,
        status=ManualRetentionPreferenceStatus.IDLE,
    )


class ManualRetentionPreferenceStore(Protocol):
    """Keeps manual retention preferences by code."""

    def find(self, code: str) -> ManualRetentionPreference | None: ...

    def save(self, item: ManualRetentionPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRetentionPreference]: ...


@dataclass
class MemoryManualRetentionPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRetentionPreference]
    order: list[str]

    def find(self, code: str) -> ManualRetentionPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRetentionPreference) -> None:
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

    def list(self) -> list[ManualRetentionPreference]:
        out: list[ManualRetentionPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_retention_preference_store() -> ManualRetentionPreferenceStore:
    return MemoryManualRetentionPreferenceStore(items={}, order=[])


@dataclass
class CachedManualRetentionPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRetentionPreferenceStore
    entries: dict[str, ManualRetentionPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRetentionPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRetentionPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRetentionPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRetentionPreference]:
        return self.inner.list()


def new_cached_manual_retention_preference_store(
    inner: MemoryManualRetentionPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ManualRetentionPreferenceStore:
    return CachedManualRetentionPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRetentionPreferenceQuery:
    """Selects manual retention preferences. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRetentionPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRetentionPreference]) -> list[ManualRetentionPreference]:
        matched: list[ManualRetentionPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_retention_preferences(
    store: ManualRetentionPreferenceStore,
    query: ManualRetentionPreferenceQuery,
) -> list[ManualRetentionPreference]:
    return query.apply(store.list())


class ManualRetentionPreferenceAdjuster(Protocol):
    """One step of the manual retention preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRetentionPreference, value: float) -> float: ...


@dataclass
class CapManualRetentionPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRetentionPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelManualRetentionPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ManualRetentionPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualRetentionPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRetentionPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualRetentionPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRetentionPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualRetentionPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualRetentionPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualRetentionPreferenceAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: ManualRetentionPreference, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class ManualRetentionPreferenceEngine:
    """Runs the manual retention preference steps in order and keeps a trace of each."""

    steps: list[ManualRetentionPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualRetentionPreference) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRetentionPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_retention_preference_engine() -> ManualRetentionPreferenceEngine:
    return ManualRetentionPreferenceEngine(
        steps=[CapManualRetentionPreferenceAdjuster(cap=30066.0), ChannelManualRetentionPreferenceAdjuster(factors={"central": 1.27}), TieredManualRetentionPreferenceAdjuster(bounds=[140.0, 6822.0], rates=[0.88, 0.88]), RoundingManualRetentionPreferenceAdjuster(step=0.25), PercentManualRetentionPreferenceAdjuster(percent=15.0), ManualRetentionPreferenceAccuracyOffsetAdjuster(weight=0.7)],
        trace=[],
        floor=1.2,
        ceiling=7901.4,
    )


@dataclass
class ManualRetentionPreferenceView:
    """How screens and exports show a manual retention preference."""

    code: str
    label: str
    phone_text: str
    reviewer_text: str
    channel_text: str
    accuracy: str
    created_at: str
    status_label: str


def to_manual_retention_preference_view(item: ManualRetentionPreference) -> ManualRetentionPreferenceView:
    return ManualRetentionPreferenceView(
        code=item.code,
        label=item.label,
        phone_text=truncate(item.phone, 40),
        reviewer_text=item.reviewer,
        channel_text=truncate(item.channel, 80),
        accuracy=format(item.accuracy, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_retention_preference_views(
    items: list[ManualRetentionPreference],
) -> list[ManualRetentionPreferenceView]:
    views: list[ManualRetentionPreferenceView] = []
    for item in items:
        views.append(to_manual_retention_preference_view(item))
    return views


def sum_manual_retention_preference_view(view: ManualRetentionPreferenceView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_created_at = int(view.created_at)
    return parsed_accuracy + float(parsed_created_at)


@dataclass
class ManualRetentionPreferenceReport:
    """Totals of manual retention preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_manual_retention_preference_report(
    title: str,
    items: list[ManualRetentionPreference],
    clock: Clock,
) -> ManualRetentionPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualRetentionPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_retention_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95120.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95120.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_retention_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
