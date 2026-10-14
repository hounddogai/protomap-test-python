"""Incident variances: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentVarianceStatus(StrEnum):
    """Where a incident variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IncidentVariance:
    """The record of a incident variance and its current status."""

    code: str
    label: str
    reviewer: str
    amount: float
    country: str
    status: IncidentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentVarianceStatus) -> bool:
        match self.status:
            case IncidentVarianceStatus.REQUESTED:
                match next_:
                    case IncidentVarianceStatus.REVOKED | IncidentVarianceStatus.EXPIRED:
                        return True
                return False
            case IncidentVarianceStatus.GRANTED:
                return next_ == IncidentVarianceStatus.REVOKED
            case IncidentVarianceStatus.REVOKED:
                return next_ == IncidentVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: IncidentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> IncidentVariance:
        return IncidentVariance(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            amount=self.amount,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_incident_variance(code: str, label: str) -> IncidentVariance:
    """Starts a incident variance in status requested."""
    return IncidentVariance(
        code=code,
        label=label,
        reviewer="",
        amount=0.0,
        country="",
        status=IncidentVarianceStatus.REQUESTED,
    )


class IncidentVarianceStore(Protocol):
    """Keeps incident variances by code."""

    def find(self, code: str) -> IncidentVariance | None: ...

    def save(self, item: IncidentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentVariance]: ...


@dataclass
class MemoryIncidentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentVariance]
    order: list[str]

    def find(self, code: str) -> IncidentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentVariance) -> None:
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

    def list(self) -> list[IncidentVariance]:
        out: list[IncidentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_variance_store() -> IncidentVarianceStore:
    return MemoryIncidentVarianceStore(items={}, order=[])


@dataclass
class CachedIncidentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentVarianceStore
    entries: dict[str, IncidentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentVariance]:
        return self.inner.list()


def new_cached_incident_variance_store(
    inner: MemoryIncidentVarianceStore,
    ttl: int,
    clock: Clock,
) -> IncidentVarianceStore:
    return CachedIncidentVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentVarianceQuery:
    """Selects incident variances. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentVariance) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentVariance]) -> list[IncidentVariance]:
        matched: list[IncidentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_variances(store: IncidentVarianceStore, query: IncidentVarianceQuery) -> list[IncidentVariance]:
    return query.apply(store.list())


class IncidentVarianceStep(Protocol):
    """One step of the incident variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentVariance, value: float) -> float: ...


@dataclass
class RoundingIncidentVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIncidentVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentIncidentVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIncidentVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryIncidentVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: IncidentVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentVarianceAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: IncidentVariance, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class IncidentVarianceEngine:
    """Runs the incident variance steps in order and keeps a trace of each."""

    steps: list[IncidentVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentVariance) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[IncidentVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_variance_engine() -> IncidentVarianceEngine:
    return IncidentVarianceEngine(
        steps=[RoundingIncidentVarianceAdjuster(step=0.5), TieredIncidentVarianceAdjuster(bounds=[424.0, 5892.0], rates=[0.96, 1.01]), PercentIncidentVarianceAdjuster(percent=-23.2), CapIncidentVarianceAdjuster(cap=9664.0), CountryIncidentVarianceAdjuster(factors={"retail": 1.14, "online": 1.2, "east": 1.14}), IncidentVarianceAmountOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=0.8,
        ceiling=56804.2,
    )


@dataclass
class IncidentVarianceView:
    """How screens and exports show a incident variance."""

    code: str
    label: str
    reviewer: str
    amount: str
    country: str
    status_label: str


def to_incident_variance_view(item: IncidentVariance) -> IncidentVarianceView:
    return IncidentVarianceView(
        code=truncate(item.code, 80),
        label=item.label,
        reviewer=item.reviewer,
        amount=format(item.amount, ".2f"),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_incident_variance_views(items: list[IncidentVariance]) -> list[IncidentVarianceView]:
    views: list[IncidentVarianceView] = []
    for item in items:
        views.append(to_incident_variance_view(item))
    return views


def sum_incident_variance_view(view: IncidentVarianceView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class IncidentVarianceReport:
    """Totals of incident variances by country."""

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


def build_incident_variance_report(
    title: str,
    items: list[IncidentVariance],
    clock: Clock,
) -> IncidentVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return IncidentVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def incident_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
