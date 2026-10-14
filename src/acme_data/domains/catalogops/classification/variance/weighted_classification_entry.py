"""Weighted classification entries: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedClassificationEntryStatus(StrEnum):
    """Where a weighted classification entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedClassificationEntry:
    """The record of a weighted classification entry and its current status."""

    code: str
    name: str
    channel: str
    margin: float
    description: str
    feature_name: str
    currency: str
    priority: int
    row_count: int
    sample_rate: float
    status: WeightedClassificationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedClassificationEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedClassificationEntryStatus) -> bool:
        match self.status:
            case WeightedClassificationEntryStatus.NEW:
                return next_ == WeightedClassificationEntryStatus.FAILED
            case WeightedClassificationEntryStatus.QUEUED:
                match next_:
                    case WeightedClassificationEntryStatus.DONE | WeightedClassificationEntryStatus.FAILED:
                        return True
                return False
            case WeightedClassificationEntryStatus.RUNNING:
                return next_ == WeightedClassificationEntryStatus.FAILED
            case WeightedClassificationEntryStatus.DONE:
                match next_:
                    case WeightedClassificationEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedClassificationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted classification entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(float(self.priority) - float(self.row_count), 2)

    def copy(self) -> WeightedClassificationEntry:
        return WeightedClassificationEntry(
            code=self.code,
            name=self.name,
            channel=self.channel,
            margin=self.margin,
            description=self.description,
            feature_name=self.feature_name,
            currency=self.currency,
            priority=self.priority,
            row_count=self.row_count,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_classification_entry(code: str, name: str) -> WeightedClassificationEntry:
    """Starts a weighted classification entry in status new."""
    return WeightedClassificationEntry(
        code=code,
        name=name,
        channel="",
        margin=0.0,
        description="",
        feature_name="",
        currency="",
        priority=0,
        row_count=0,
        sample_rate=0.0,
        status=WeightedClassificationEntryStatus.NEW,
    )


class WeightedClassificationEntryStore(Protocol):
    """Keeps weighted classification entries by code."""

    def find(self, code: str) -> WeightedClassificationEntry | None: ...

    def save(self, item: WeightedClassificationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedClassificationEntry]: ...


@dataclass
class MemoryWeightedClassificationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedClassificationEntry]
    order: list[str]

    def find(self, code: str) -> WeightedClassificationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedClassificationEntry) -> None:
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

    def list(self) -> list[WeightedClassificationEntry]:
        out: list[WeightedClassificationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_classification_entry_store() -> WeightedClassificationEntryStore:
    return MemoryWeightedClassificationEntryStore(items={}, order=[])


@dataclass
class CachedWeightedClassificationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedClassificationEntryStore
    entries: dict[str, WeightedClassificationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedClassificationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedClassificationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedClassificationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedClassificationEntry]:
        return self.inner.list()


def new_cached_weighted_classification_entry_store(
    inner: MemoryWeightedClassificationEntryStore,
    ttl: int,
    clock: Clock,
) -> WeightedClassificationEntryStore:
    return CachedWeightedClassificationEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedClassificationEntryQuery:
    """Selects weighted classification entries. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedClassificationEntry) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedClassificationEntry]) -> list[WeightedClassificationEntry]:
        matched: list[WeightedClassificationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_classification_entries(
    store: WeightedClassificationEntryStore,
    query: WeightedClassificationEntryQuery,
) -> list[WeightedClassificationEntry]:
    return query.apply(store.list())


class WeightedClassificationEntryFactor(Protocol):
    """One step of the weighted classification entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedClassificationEntry, value: float) -> float: ...


@dataclass
class CapWeightedClassificationEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedClassificationEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedClassificationEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedClassificationEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedClassificationEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedClassificationEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedClassificationEntryEngine:
    """Runs the weighted classification entry steps in order and keeps a trace of each."""

    steps: list[WeightedClassificationEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedClassificationEntry) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[WeightedClassificationEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_classification_entry_engine(flags: Registry) -> WeightedClassificationEntryEngine:
    return WeightedClassificationEntryEngine(
        steps=[CapWeightedClassificationEntryAdjuster(cap=22156.0), FlaggedWeightedClassificationEntryAdjuster(flags=flags, flag="weighted-classification-entry-primary", percent=10.0), PercentWeightedClassificationEntryAdjuster(percent=-1.2)],
        trace=[],
        floor=4.5,
        ceiling=58049.8,
    )


@dataclass
class WeightedClassificationEntryView:
    """How screens and exports show a weighted classification entry."""

    code: str
    name: str
    channel: str
    margin_text: str
    description_text: str
    feature_name: str
    currency: str
    priority: str
    row_count: str
    sample_rate: str
    status_label: str


def to_weighted_classification_entry_view(item: WeightedClassificationEntry) -> WeightedClassificationEntryView:
    return WeightedClassificationEntryView(
        code=truncate(item.code, 64),
        name=item.name,
        channel=item.channel,
        margin_text=format(item.margin, ".2f"),
        description_text=item.description,
        feature_name=item.feature_name,
        currency=item.currency,
        priority=str(item.priority),
        row_count=str(item.row_count),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_classification_entry_views(
    items: list[WeightedClassificationEntry],
) -> list[WeightedClassificationEntryView]:
    views: list[WeightedClassificationEntryView] = []
    for item in items:
        views.append(to_weighted_classification_entry_view(item))
    return views


def sum_weighted_classification_entry_view(view: WeightedClassificationEntryView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_priority = int(view.priority)
    parsed_row_count = int(view.row_count)
    return parsed_margin + float(parsed_priority) + float(parsed_row_count)


@dataclass
class WeightedClassificationEntryReport:
    """Totals of weighted classification entries by channel."""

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


def build_weighted_classification_entry_report(
    title: str,
    items: list[WeightedClassificationEntry],
    clock: Clock,
) -> WeightedClassificationEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedClassificationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_classification_entry_code(code: str) -> str:
    """Puts a weighted classification entry code in its canonical WCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCE-"):
        return clean
    return f"WCE-{clean.replace(' ', '-')}"


def probe_weighted_classification_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-classification-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
