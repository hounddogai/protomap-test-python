"""Training run entries: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.estimate.evaluation_policy import normalize_evaluation_policy_code
from acme_data.domains.mlops.evaluation.estimate.evaluation_tier import EvaluationTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunEntryStatus(StrEnum):
    """Where a training run entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TrainingRunEntry:
    """A training run entry as the training run team keeps it."""

    code: str
    name: str
    margin: float
    starts_at: int
    attributes: dict[str, str]
    status: TrainingRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunEntryStatus) -> bool:
        match self.status:
            case TrainingRunEntryStatus.CREATED:
                match next_:
                    case TrainingRunEntryStatus.RETIRED:
                        return True
                return False
            case TrainingRunEntryStatus.VALIDATED:
                match next_:
                    case TrainingRunEntryStatus.PUBLISHED | TrainingRunEntryStatus.RETIRED:
                        return True
                return False
            case TrainingRunEntryStatus.PUBLISHED:
                return next_ == TrainingRunEntryStatus.RETIRED
        return False

    def move_to(self, next_: TrainingRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.starts_at) + self.margin, 2)

    def copy(self) -> TrainingRunEntry:
        return TrainingRunEntry(
            code=self.code,
            name=self.name,
            margin=self.margin,
            starts_at=self.starts_at,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_entry(code: str, name: str) -> TrainingRunEntry:
    """Starts a training run entry in status created."""
    return TrainingRunEntry(
        code=code,
        name=name,
        margin=0.0,
        starts_at=0,
        attributes={},
        status=TrainingRunEntryStatus.CREATED,
    )


class TrainingRunEntryStore(Protocol):
    """Keeps training run entries by code."""

    def find(self, code: str) -> TrainingRunEntry | None: ...

    def save(self, item: TrainingRunEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunEntry]: ...


@dataclass
class MemoryTrainingRunEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunEntry]
    order: list[str]

    def find(self, code: str) -> TrainingRunEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunEntry) -> None:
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

    def list(self) -> list[TrainingRunEntry]:
        out: list[TrainingRunEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_entry_store() -> TrainingRunEntryStore:
    return MemoryTrainingRunEntryStore(items={}, order=[])


@dataclass
class CachedTrainingRunEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunEntryStore
    entries: dict[str, TrainingRunEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunEntry]:
        return self.inner.list()


def new_cached_training_run_entry_store(
    inner: MemoryTrainingRunEntryStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunEntryStore:
    return CachedTrainingRunEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunEntryQuery:
    """Selects training run entries. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunEntry]) -> list[TrainingRunEntry]:
        matched: list[TrainingRunEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_entries(store: TrainingRunEntryStore, query: TrainingRunEntryQuery) -> list[TrainingRunEntry]:
    return query.apply(store.list())


class TrainingRunEntryModifier(Protocol):
    """One step of the training run entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunEntry, value: float) -> float: ...


@dataclass
class PercentTrainingRunEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTrainingRunEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TrainingRunEntryMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: TrainingRunEntry, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class RoundingTrainingRunEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameTrainingRunEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TrainingRunEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTrainingRunEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunEntryEngine:
    """Runs the training run entry steps in order and keeps a trace of each."""

    steps: list[TrainingRunEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunEntry) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_entry_engine() -> TrainingRunEntryEngine:
    return TrainingRunEntryEngine(
        steps=[PercentTrainingRunEntryAdjuster(percent=4.5), TieredTrainingRunEntryAdjuster(bounds=[7227.0, 9229.0], rates=[0.96, 0.9]), TrainingRunEntryMarginOffsetAdjuster(weight=1.25), RoundingTrainingRunEntryAdjuster(step=0.05), NameTrainingRunEntryAdjuster(factors={"retail": 1.26, "north": 1.34}), CapTrainingRunEntryAdjuster(cap=25198.0)],
        trace=[],
        floor=1.1,
        ceiling=13316.8,
    )


@dataclass
class TrainingRunEntryView:
    """How screens and exports show a training run entry."""

    code: str
    name_text: str
    margin_text: str
    starts_at: str
    status_label: str


def to_training_run_entry_view(item: TrainingRunEntry) -> TrainingRunEntryView:
    return TrainingRunEntryView(
        code=item.code,
        name_text=item.name,
        margin_text=format(item.margin, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_entry_views(items: list[TrainingRunEntry]) -> list[TrainingRunEntryView]:
    views: list[TrainingRunEntryView] = []
    for item in items:
        views.append(to_training_run_entry_view(item))
    return views


def sum_training_run_entry_view(view: TrainingRunEntryView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_margin + float(parsed_starts_at)


@dataclass
class TrainingRunEntryReport:
    """Totals of training run entries by name."""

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


def build_training_run_entry_report(
    title: str,
    items: list[TrainingRunEntry],
    clock: Clock,
) -> TrainingRunEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_training_run_entry_code(code: str) -> str:
    """Puts a training run entry code in its canonical TRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRE-"):
        return clean
    return f"TRE-{clean.replace(' ', '-')}"


def training_run_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def training_run_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_evaluation_tiers_for_entry(items: list[EvaluationTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_training_run_entries_from_tier(items: list[EvaluationTier]) -> list[TrainingRunEntry]:
    out: list[TrainingRunEntry] = []
    for item in items:
        derived = new_training_run_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_training_run_entry(item: TrainingRunEntry) -> str:
    return normalize_evaluation_policy_code(item.code)
