"""Expectation variances: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_exception.incident_group import IncidentGroup
from acme_data.domains.quality.incident.incident_exception.scheduled_incident_exception import (
    classify_scheduled_incident_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ExpectationVarianceStatus(StrEnum):
    """Where a expectation variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExpectationVariance:
    """A expectation variance. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    source: str
    label: str
    dataset_id: str
    cost: float
    checksum: str
    row_count: int
    accuracy: float
    status: ExpectationVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationVarianceStatus) -> bool:
        match self.status:
            case ExpectationVarianceStatus.CREATED:
                match next_:
                    case ExpectationVarianceStatus.VALIDATED | ExpectationVarianceStatus.RETIRED:
                        return True
                return False
            case ExpectationVarianceStatus.VALIDATED:
                return next_ == ExpectationVarianceStatus.PUBLISHED
            case ExpectationVarianceStatus.PUBLISHED:
                match next_:
                    case ExpectationVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'expectation variance'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.accuracy - float(self.row_count), 2)

    def copy(self) -> ExpectationVariance:
        return ExpectationVariance(
            code=self.code,
            title=self.title,
            region=self.region,
            source=self.source,
            label=self.label,
            dataset_id=self.dataset_id,
            cost=self.cost,
            checksum=self.checksum,
            row_count=self.row_count,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_expectation_variance(code: str, title: str) -> ExpectationVariance:
    """Starts a expectation variance in status created."""
    return ExpectationVariance(
        code=code,
        title=title,
        region="",
        source="",
        label="",
        dataset_id="",
        cost=0.0,
        checksum="",
        row_count=0,
        accuracy=0.0,
        status=ExpectationVarianceStatus.CREATED,
    )


class ExpectationVarianceStore(Protocol):
    """Keeps expectation variances by code."""

    def find(self, code: str) -> ExpectationVariance | None: ...

    def save(self, item: ExpectationVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationVariance]: ...


@dataclass
class MemoryExpectationVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationVariance]
    order: list[str]

    def find(self, code: str) -> ExpectationVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationVariance) -> None:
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

    def list(self) -> list[ExpectationVariance]:
        out: list[ExpectationVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_variance_store() -> ExpectationVarianceStore:
    return MemoryExpectationVarianceStore(items={}, order=[])


@dataclass
class CachedExpectationVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationVarianceStore
    entries: dict[str, ExpectationVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationVariance]:
        return self.inner.list()


def new_cached_expectation_variance_store(
    inner: MemoryExpectationVarianceStore,
    ttl: int,
    clock: Clock,
) -> ExpectationVarianceStore:
    return CachedExpectationVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationVarianceQuery:
    """Selects expectation variances. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationVariance) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationVariance]) -> list[ExpectationVariance]:
        matched: list[ExpectationVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_variances(
    store: ExpectationVarianceStore,
    query: ExpectationVarianceQuery,
) -> list[ExpectationVariance]:
    return query.apply(store.list())


class ExpectationVarianceModifier(Protocol):
    """One step of the expectation variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationVariance, value: float) -> float: ...


@dataclass
class FlaggedExpectationVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExpectationVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumExpectationVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExpectationVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExpectationVarianceAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: ExpectationVariance, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class ExpectationVarianceEngine:
    """Runs the expectation variance steps in order and keeps a trace of each."""

    steps: list[ExpectationVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationVariance) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_variance_engine(flags: Registry) -> ExpectationVarianceEngine:
    return ExpectationVarianceEngine(
        steps=[FlaggedExpectationVarianceAdjuster(flags=flags, flag="expectation-variance-pending", percent=-7.4), RoundingExpectationVarianceAdjuster(step=0.05), MinimumExpectationVarianceAdjuster(minimum=39.8), TieredExpectationVarianceAdjuster(bounds=[1909.0, 9165.0], rates=[1.0, 1.18]), ExpectationVarianceAccuracyOffsetAdjuster(weight=0.37)],
        trace=[],
        floor=1.8,
        ceiling=35907.3,
    )


@dataclass
class ExpectationVarianceView:
    """How screens and exports show a expectation variance."""

    code: str
    title: str
    region: str
    source_text: str
    label: str
    dataset_id: str
    cost_text: str
    checksum: str
    row_count: str
    accuracy: str
    status_label: str


def to_expectation_variance_view(item: ExpectationVariance) -> ExpectationVarianceView:
    return ExpectationVarianceView(
        code=item.code,
        title=item.title,
        region=item.region,
        source_text=item.source,
        label=item.label,
        dataset_id=item.dataset_id,
        cost_text=format(item.cost, ".2f"),
        checksum=item.checksum,
        row_count=str(item.row_count),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_variance_views(items: list[ExpectationVariance]) -> list[ExpectationVarianceView]:
    views: list[ExpectationVarianceView] = []
    for item in items:
        views.append(to_expectation_variance_view(item))
    return views


def sum_expectation_variance_view(view: ExpectationVarianceView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_row_count = int(view.row_count)
    parsed_accuracy = float(view.accuracy)
    return parsed_cost + float(parsed_row_count) + parsed_accuracy


def expectation_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45481.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45481.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_expectation_variance_code(code: str) -> str:
    """Puts a expectation variance code in its canonical EV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EV-"):
        return clean
    return f"EV-{clean.replace(' ', '-')}"


def expectation_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_incident_groups_for_variance(items: list[IncidentGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_expectation_variances_from_group(items: list[IncidentGroup]) -> list[ExpectationVariance]:
    out: list[ExpectationVariance] = []
    for item in items:
        derived = new_expectation_variance(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_expectation_variance(item: ExpectationVariance) -> str:
    return classify_scheduled_incident_exception(item.weighted_value())
