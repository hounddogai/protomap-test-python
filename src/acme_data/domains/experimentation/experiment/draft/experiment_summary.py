"""Experiment summaries: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.preference.adaptive_guardrail_preference import (
    normalize_adaptive_guardrail_preference_code,
)
from acme_data.domains.experimentation.guardrail.preference.scheduled_guardrail_reservation import (
    ScheduledGuardrailReservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentSummaryStatus(StrEnum):
    """Where a experiment summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentSummary:
    """A experiment summary as the experiment team keeps it."""

    code: str
    name: str
    quantity: int
    accuracy: float
    country: str
    tags: list[str]
    amount: float
    revision: int
    status: ExperimentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentSummaryStatus) -> bool:
        match self.status:
            case ExperimentSummaryStatus.NEW:
                match next_:
                    case ExperimentSummaryStatus.QUEUED | ExperimentSummaryStatus.DONE:
                        return True
                return False
            case ExperimentSummaryStatus.QUEUED:
                return next_ == ExperimentSummaryStatus.FAILED
            case ExperimentSummaryStatus.RUNNING:
                return next_ == ExperimentSummaryStatus.DONE
            case ExperimentSummaryStatus.DONE:
                return next_ == ExperimentSummaryStatus.FAILED
        return False

    def move_to(self, next_: ExperimentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'experiment summary'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(self.accuracy - self.amount, 2)

    def copy(self) -> ExperimentSummary:
        return ExperimentSummary(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            accuracy=self.accuracy,
            country=self.country,
            tags=self.tags,
            amount=self.amount,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_experiment_summary(code: str, name: str) -> ExperimentSummary:
    """Starts a experiment summary in status new."""
    return ExperimentSummary(
        code=code,
        name=name,
        quantity=0,
        accuracy=0.0,
        country="",
        tags=[],
        amount=0.0,
        revision=0,
        status=ExperimentSummaryStatus.NEW,
    )


class ExperimentSummaryStore(Protocol):
    """Keeps experiment summaries by code."""

    def find(self, code: str) -> ExperimentSummary | None: ...

    def save(self, item: ExperimentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentSummary]: ...


@dataclass
class MemoryExperimentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentSummary]
    order: list[str]

    def find(self, code: str) -> ExperimentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentSummary) -> None:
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

    def list(self) -> list[ExperimentSummary]:
        out: list[ExperimentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_summary_store() -> ExperimentSummaryStore:
    return MemoryExperimentSummaryStore(items={}, order=[])


@dataclass
class CachedExperimentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentSummaryStore
    entries: dict[str, ExperimentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentSummary]:
        return self.inner.list()


def new_cached_experiment_summary_store(
    inner: MemoryExperimentSummaryStore,
    ttl: int,
    clock: Clock,
) -> ExperimentSummaryStore:
    return CachedExperimentSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentSummaryQuery:
    """Selects experiment summaries. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentSummary]) -> list[ExperimentSummary]:
        matched: list[ExperimentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_summaries(
    store: ExperimentSummaryStore,
    query: ExperimentSummaryQuery,
) -> list[ExperimentSummary]:
    return query.apply(store.list())


class ExperimentSummaryAdjuster(Protocol):
    """One step of the experiment summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentSummary, value: float) -> float: ...


@dataclass
class ExperimentSummaryQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ExperimentSummary, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapExperimentSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExperimentSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExperimentSummaryEngine:
    """Runs the experiment summary steps in order and keeps a trace of each."""

    steps: list[ExperimentSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExperimentSummary) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_experiment_summary_engine() -> ExperimentSummaryEngine:
    return ExperimentSummaryEngine(
        steps=[ExperimentSummaryQuantityOffsetAdjuster(weight=0.4), CapExperimentSummaryAdjuster(cap=29341.0), TieredExperimentSummaryAdjuster(bounds=[5200.0, 6285.0, 6558.0, 9353.0], rates=[1.06, 1.04, 0.86, 1.16])],
        trace=[],
        floor=1.2,
        ceiling=87772.5,
    )


@dataclass
class ExperimentSummaryView:
    """How screens and exports show a experiment summary."""

    code: str
    name_text: str
    quantity: str
    accuracy: str
    country: str
    amount: str
    revision: str
    status_label: str


def to_experiment_summary_view(item: ExperimentSummary) -> ExperimentSummaryView:
    return ExperimentSummaryView(
        code=truncate(item.code, 64),
        name_text=item.name,
        quantity=str(item.quantity),
        accuracy=format(item.accuracy, ".2f"),
        country=item.country,
        amount=format(item.amount, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_summary_views(items: list[ExperimentSummary]) -> list[ExperimentSummaryView]:
    views: list[ExperimentSummaryView] = []
    for item in items:
        views.append(to_experiment_summary_view(item))
    return views


def sum_experiment_summary_view(view: ExperimentSummaryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_accuracy = float(view.accuracy)
    parsed_amount = float(view.amount)
    return float(parsed_quantity) + parsed_accuracy + parsed_amount


@dataclass
class ExperimentSummaryReport:
    """Totals of experiment summaries by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_experiment_summary_report(
    title: str,
    items: list[ExperimentSummary],
    clock: Clock,
) -> ExperimentSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_experiment_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_experiment_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27358.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27358.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_guardrail_reservations_for_summary(
    items: list[ScheduledGuardrailReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_experiment_summaries_from_reservation(
    items: list[ScheduledGuardrailReservation],
) -> list[ExperimentSummary]:
    out: list[ExperimentSummary] = []
    for item in items:
        derived = new_experiment_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_experiment_summary(item: ExperimentSummary) -> str:
    return normalize_adaptive_guardrail_preference_code(item.code)
