"""Manual retention groups: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualRetentionGroupStatus(StrEnum):
    """Where a manual retention group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualRetentionGroup:
    """The record of a manual retention group and its current status."""

    code: str
    name: str
    phone: str
    budget: float
    priority: int
    attempts: int
    row_count: int
    status: ManualRetentionGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRetentionGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualRetentionGroupStatus) -> bool:
        match self.status:
            case ManualRetentionGroupStatus.NEW:
                return next_ == ManualRetentionGroupStatus.QUEUED
            case ManualRetentionGroupStatus.QUEUED:
                return next_ == ManualRetentionGroupStatus.FAILED
            case ManualRetentionGroupStatus.RUNNING:
                return next_ == ManualRetentionGroupStatus.DONE or next_ == ManualRetentionGroupStatus.FAILED
            case ManualRetentionGroupStatus.DONE:
                return next_ == ManualRetentionGroupStatus.FAILED
        return False

    def move_to(self, next_: ManualRetentionGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual retention group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual retention group'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.budget * float(self.row_count), 2)

    def copy(self) -> ManualRetentionGroup:
        return ManualRetentionGroup(
            code=self.code,
            name=self.name,
            phone=self.phone,
            budget=self.budget,
            priority=self.priority,
            attempts=self.attempts,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_retention_group(code: str, name: str) -> ManualRetentionGroup:
    """Starts a manual retention group in status new."""
    return ManualRetentionGroup(
        code=code,
        name=name,
        phone="",
        budget=0.0,
        priority=0,
        attempts=0,
        row_count=0,
        status=ManualRetentionGroupStatus.NEW,
    )


class ManualRetentionGroupStore(Protocol):
    """Keeps manual retention groups by code."""

    def find(self, code: str) -> ManualRetentionGroup | None: ...

    def save(self, item: ManualRetentionGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRetentionGroup]: ...


@dataclass
class MemoryManualRetentionGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRetentionGroup]
    order: list[str]

    def find(self, code: str) -> ManualRetentionGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRetentionGroup) -> None:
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

    def list(self) -> list[ManualRetentionGroup]:
        out: list[ManualRetentionGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_retention_group_store() -> ManualRetentionGroupStore:
    return MemoryManualRetentionGroupStore(items={}, order=[])


@dataclass
class CachedManualRetentionGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRetentionGroupStore
    entries: dict[str, ManualRetentionGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRetentionGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRetentionGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRetentionGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRetentionGroup]:
        return self.inner.list()


def new_cached_manual_retention_group_store(
    inner: MemoryManualRetentionGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualRetentionGroupStore:
    return CachedManualRetentionGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRetentionGroupQuery:
    """Selects manual retention groups. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRetentionGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRetentionGroup]) -> list[ManualRetentionGroup]:
        matched: list[ManualRetentionGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_retention_groups(
    store: ManualRetentionGroupStore,
    query: ManualRetentionGroupQuery,
) -> list[ManualRetentionGroup]:
    return query.apply(store.list())


class ManualRetentionGroupAdjuster(Protocol):
    """One step of the manual retention group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRetentionGroup, value: float) -> float: ...


@dataclass
class RoundingManualRetentionGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRetentionGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualRetentionGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRetentionGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualRetentionGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualRetentionGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualRetentionGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualRetentionGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualRetentionGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRetentionGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualRetentionGroupEngine:
    """Runs the manual retention group steps in order and keeps a trace of each."""

    steps: list[ManualRetentionGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualRetentionGroup) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ManualRetentionGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_retention_group_engine(flags: Registry) -> ManualRetentionGroupEngine:
    return ManualRetentionGroupEngine(
        steps=[RoundingManualRetentionGroupAdjuster(step=0.25), TieredManualRetentionGroupAdjuster(bounds=[463.0, 843.0, 3528.0, 7443.0], rates=[0.81, 1.06, 0.84, 1.06]), PercentManualRetentionGroupAdjuster(percent=5.2), MinimumManualRetentionGroupAdjuster(minimum=10.8), FlaggedManualRetentionGroupAdjuster(flags=flags, flag="manual-retention-group-batched", percent=-1.3)],
        trace=[],
        floor=1.1,
        ceiling=76993.4,
    )


@dataclass
class ManualRetentionGroupView:
    """How screens and exports show a manual retention group."""

    code: str
    name_text: str
    phone_text: str
    budget: str
    priority_text: str
    attempts: str
    row_count: str
    status_label: str


def to_manual_retention_group_view(item: ManualRetentionGroup) -> ManualRetentionGroupView:
    return ManualRetentionGroupView(
        code=item.code,
        name_text=item.name,
        phone_text=item.phone,
        budget=format(item.budget, ".2f"),
        priority_text=str(item.priority),
        attempts=str(item.attempts),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_manual_retention_group_views(items: list[ManualRetentionGroup]) -> list[ManualRetentionGroupView]:
    views: list[ManualRetentionGroupView] = []
    for item in items:
        views.append(to_manual_retention_group_view(item))
    return views


def sum_manual_retention_group_view(view: ManualRetentionGroupView) -> float:
    parsed_budget = float(view.budget)
    parsed_priority = int(view.priority_text)
    parsed_attempts = int(view.attempts)
    return parsed_budget + float(parsed_priority) + float(parsed_attempts)


@dataclass
class ManualRetentionGroupReport:
    """Totals of manual retention groups by name."""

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


def build_manual_retention_group_report(
    title: str,
    items: list[ManualRetentionGroup],
    clock: Clock,
) -> ManualRetentionGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualRetentionGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_retention_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_retention_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
