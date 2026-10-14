"""Query cost overrides: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostOverrideStatus(StrEnum):
    """Where a query cost override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryCostOverride:
    """The record of a query cost override and its current status."""

    code: str
    label: str
    quantity: int
    drift: float
    contact_email: str
    source: str
    cost: float
    status: QueryCostOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostOverrideStatus) -> bool:
        match self.status:
            case QueryCostOverrideStatus.REQUESTED:
                match next_:
                    case QueryCostOverrideStatus.GRANTED | QueryCostOverrideStatus.REVOKED:
                        return True
                return False
            case QueryCostOverrideStatus.GRANTED:
                return next_ == QueryCostOverrideStatus.REVOKED
            case QueryCostOverrideStatus.REVOKED:
                match next_:
                    case QueryCostOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.cost * self.drift, 2)

    def copy(self) -> QueryCostOverride:
        return QueryCostOverride(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            drift=self.drift,
            contact_email=self.contact_email,
            source=self.source,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_cost_override(code: str, label: str) -> QueryCostOverride:
    """Starts a query cost override in status requested."""
    return QueryCostOverride(
        code=code,
        label=label,
        quantity=0,
        drift=0.0,
        contact_email="",
        source="",
        cost=0.0,
        status=QueryCostOverrideStatus.REQUESTED,
    )


class QueryCostOverrideStore(Protocol):
    """Keeps query cost overrides by code."""

    def find(self, code: str) -> QueryCostOverride | None: ...

    def save(self, item: QueryCostOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostOverride]: ...


@dataclass
class MemoryQueryCostOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostOverride]
    order: list[str]

    def find(self, code: str) -> QueryCostOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostOverride) -> None:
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

    def list(self) -> list[QueryCostOverride]:
        out: list[QueryCostOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_override_store() -> QueryCostOverrideStore:
    return MemoryQueryCostOverrideStore(items={}, order=[])


@dataclass
class CachedQueryCostOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostOverrideStore
    entries: dict[str, QueryCostOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostOverride]:
        return self.inner.list()


def new_cached_query_cost_override_store(
    inner: MemoryQueryCostOverrideStore,
    ttl: int,
    clock: Clock,
) -> QueryCostOverrideStore:
    return CachedQueryCostOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostOverrideQuery:
    """Selects query cost overrides. Empty fields match all."""

    source: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostOverride]) -> list[QueryCostOverride]:
        matched: list[QueryCostOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_overrides(
    store: QueryCostOverrideStore,
    query: QueryCostOverrideQuery,
) -> list[QueryCostOverride]:
    return query.apply(store.list())


class QueryCostOverrideModifier(Protocol):
    """One step of the query cost override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostOverride, value: float) -> float: ...


@dataclass
class QueryCostOverrideQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: QueryCostOverride, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapQueryCostOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingQueryCostOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumQueryCostOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentQueryCostOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryCostOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryCostOverrideEngine:
    """Runs the query cost override steps in order and keeps a trace of each."""

    steps: list[QueryCostOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryCostOverride) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_cost_override_engine() -> QueryCostOverrideEngine:
    return QueryCostOverrideEngine(
        steps=[QueryCostOverrideQuantityOffsetAdjuster(weight=1.13), CapQueryCostOverrideAdjuster(cap=8972.0), RoundingQueryCostOverrideAdjuster(step=0.05), MinimumQueryCostOverrideAdjuster(minimum=15.9), PercentQueryCostOverrideAdjuster(percent=3.7), TieredQueryCostOverrideAdjuster(bounds=[4225.0, 5566.0, 9097.0], rates=[1.17, 1.06, 1.16])],
        trace=[],
        floor=2.2,
        ceiling=25401.9,
    )


@dataclass
class QueryCostOverrideView:
    """How screens and exports show a query cost override."""

    code: str
    label: str
    quantity_text: str
    drift: str
    contact_email: str
    source: str
    cost: str
    status_label: str


def to_query_cost_override_view(item: QueryCostOverride) -> QueryCostOverrideView:
    return QueryCostOverrideView(
        code=item.code,
        label=item.label,
        quantity_text=str(item.quantity),
        drift=format(item.drift, ".2f"),
        contact_email=item.contact_email,
        source=item.source,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_override_views(items: list[QueryCostOverride]) -> list[QueryCostOverrideView]:
    views: list[QueryCostOverrideView] = []
    for item in items:
        views.append(to_query_cost_override_view(item))
    return views


def sum_query_cost_override_view(view: QueryCostOverrideView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_drift = float(view.drift)
    parsed_cost = float(view.cost)
    return float(parsed_quantity) + parsed_drift + parsed_cost


@dataclass
class QueryCostOverrideReport:
    """Totals of query cost overrides by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_query_cost_override_report(
    title: str,
    items: list[QueryCostOverride],
    clock: Clock,
) -> QueryCostOverrideReport:
    groups: dict[str, list[QueryCostOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return QueryCostOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_cost_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61749.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61749.0:
            break
        spent += amount
        accepted += 1
    return accepted


def query_cost_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_query_cost_override(score: float) -> str:
    """Names the band a query cost override score falls in."""
    if score < 67.4:
        return "low"
    if score < 72.1:
        return "watch"
    return "ok"


def normalize_query_cost_override_code(code: str) -> str:
    """Puts a query cost override code in its canonical QCO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCO-"):
        return clean
    return f"QCO-{clean.replace(' ', '-')}"
