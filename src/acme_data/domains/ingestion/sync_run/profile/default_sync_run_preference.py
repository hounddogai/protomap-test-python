"""Default sync run preferences: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultSyncRunPreferenceStatus(StrEnum):
    """Where a default sync run preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultSyncRunPreference:
    """One default sync run preference, with what the planners need to act on it."""

    code: str
    label: str
    priority: int
    feature_name: str
    title: str
    margin: float
    version: int
    maximum: float
    watermark: int
    status: DefaultSyncRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSyncRunPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultSyncRunPreferenceStatus) -> bool:
        match self.status:
            case DefaultSyncRunPreferenceStatus.OPEN:
                return next_ == DefaultSyncRunPreferenceStatus.ARCHIVED
            case DefaultSyncRunPreferenceStatus.IN_REVIEW:
                match next_:
                    case DefaultSyncRunPreferenceStatus.REOPENED | DefaultSyncRunPreferenceStatus.ARCHIVED:
                        return True
                return False
            case DefaultSyncRunPreferenceStatus.RESOLVED:
                return next_ == DefaultSyncRunPreferenceStatus.REOPENED
            case DefaultSyncRunPreferenceStatus.REOPENED:
                match next_:
                    case DefaultSyncRunPreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSyncRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default sync run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'default sync run preference'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.priority) - self.margin, 2)

    def copy(self) -> DefaultSyncRunPreference:
        return DefaultSyncRunPreference(
            code=self.code,
            label=self.label,
            priority=self.priority,
            feature_name=self.feature_name,
            title=self.title,
            margin=self.margin,
            version=self.version,
            maximum=self.maximum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_sync_run_preference(code: str, label: str) -> DefaultSyncRunPreference:
    """Starts a default sync run preference in status open."""
    return DefaultSyncRunPreference(
        code=code,
        label=label,
        priority=0,
        feature_name="",
        title="",
        margin=0.0,
        version=0,
        maximum=0.0,
        watermark=0,
        status=DefaultSyncRunPreferenceStatus.OPEN,
    )


class DefaultSyncRunPreferenceStore(Protocol):
    """Keeps default sync run preferences by code."""

    def find(self, code: str) -> DefaultSyncRunPreference | None: ...

    def save(self, item: DefaultSyncRunPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSyncRunPreference]: ...


@dataclass
class MemoryDefaultSyncRunPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSyncRunPreference]
    order: list[str]

    def find(self, code: str) -> DefaultSyncRunPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSyncRunPreference) -> None:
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

    def list(self) -> list[DefaultSyncRunPreference]:
        out: list[DefaultSyncRunPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_sync_run_preference_store() -> DefaultSyncRunPreferenceStore:
    return MemoryDefaultSyncRunPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultSyncRunPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSyncRunPreferenceStore
    entries: dict[str, DefaultSyncRunPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSyncRunPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSyncRunPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSyncRunPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSyncRunPreference]:
        return self.inner.list()


def new_cached_default_sync_run_preference_store(
    inner: MemoryDefaultSyncRunPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultSyncRunPreferenceStore:
    return CachedDefaultSyncRunPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSyncRunPreferenceQuery:
    """Selects default sync run preferences. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSyncRunPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSyncRunPreference]) -> list[DefaultSyncRunPreference]:
        matched: list[DefaultSyncRunPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_sync_run_preferences(
    store: DefaultSyncRunPreferenceStore,
    query: DefaultSyncRunPreferenceQuery,
) -> list[DefaultSyncRunPreference]:
    return query.apply(store.list())


class DefaultSyncRunPreferenceAdjuster(Protocol):
    """One step of the default sync run preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSyncRunPreference, value: float) -> float: ...


@dataclass
class CapDefaultSyncRunPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSyncRunPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelDefaultSyncRunPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultSyncRunPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultSyncRunPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultSyncRunPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultSyncRunPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultSyncRunPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultSyncRunPreferenceMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: DefaultSyncRunPreference, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FlaggedDefaultSyncRunPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultSyncRunPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultSyncRunPreferenceEngine:
    """Runs the default sync run preference steps in order and keeps a trace of each."""

    steps: list[DefaultSyncRunPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultSyncRunPreference) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultSyncRunPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_sync_run_preference_engine(flags: Registry) -> DefaultSyncRunPreferenceEngine:
    return DefaultSyncRunPreferenceEngine(
        steps=[CapDefaultSyncRunPreferenceAdjuster(cap=30539.0), LabelDefaultSyncRunPreferenceAdjuster(factors={"north": 0.73}), PercentDefaultSyncRunPreferenceAdjuster(percent=-10.7), MinimumDefaultSyncRunPreferenceAdjuster(minimum=5.8), DefaultSyncRunPreferenceMaximumOffsetAdjuster(weight=0.25), FlaggedDefaultSyncRunPreferenceAdjuster(flags=flags, flag="default-sync-run-preference-adaptive", percent=5.5)],
        trace=[],
        floor=0.1,
        ceiling=51801.2,
    )


@dataclass
class DefaultSyncRunPreferenceReport:
    """Totals of default sync run preferences by label."""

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


def build_default_sync_run_preference_report(
    title: str,
    items: list[DefaultSyncRunPreference],
    clock: Clock,
) -> DefaultSyncRunPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSyncRunPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_sync_run_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_sync_run_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
