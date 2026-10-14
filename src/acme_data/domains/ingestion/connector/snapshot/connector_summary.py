"""Connector summaries: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorSummaryStatus(StrEnum):
    """Where a connector summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorSummary:
    """The record of a connector summary and its current status."""

    code: str
    name: str
    batch_size: int
    currency: str
    active: bool
    freshness_hours: int
    unit: str
    dataset_id: str
    notes: str
    status: ConnectorSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorSummaryStatus) -> bool:
        match self.status:
            case ConnectorSummaryStatus.DRAFT:
                match next_:
                    case ConnectorSummaryStatus.ACTIVE | ConnectorSummaryStatus.SUSPENDED:
                        return True
                return False
            case ConnectorSummaryStatus.PENDING:
                match next_:
                    case ConnectorSummaryStatus.SUSPENDED | ConnectorSummaryStatus.CLOSED:
                        return True
                return False
            case ConnectorSummaryStatus.ACTIVE:
                match next_:
                    case ConnectorSummaryStatus.SUSPENDED | ConnectorSummaryStatus.CLOSED:
                        return True
                return False
            case ConnectorSummaryStatus.SUSPENDED:
                match next_:
                    case ConnectorSummaryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.freshness_hours) + float(self.batch_size), 2)

    def copy(self) -> ConnectorSummary:
        return ConnectorSummary(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            currency=self.currency,
            active=self.active,
            freshness_hours=self.freshness_hours,
            unit=self.unit,
            dataset_id=self.dataset_id,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_connector_summary(code: str, name: str) -> ConnectorSummary:
    """Starts a connector summary in status draft."""
    return ConnectorSummary(
        code=code,
        name=name,
        batch_size=0,
        currency="",
        active=False,
        freshness_hours=0,
        unit="",
        dataset_id="",
        notes="",
        status=ConnectorSummaryStatus.DRAFT,
    )


class ConnectorSummaryRule(Protocol):
    """A rule a connector summary must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorSummary) -> list[str]: ...


@dataclass
class ConnectorSummaryNameLengthRule:
    max_length: int

    def check(self, item: ConnectorSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorSummaryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorSummary) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorSummaryRequiredCurrencyRule:
    message: str

    def check(self, item: ConnectorSummary) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorSummaryValidator:
    """Runs every rule of a connector summary."""

    rules: list[ConnectorSummaryRule]

    def validate(self, item: ConnectorSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_summary_validator() -> ConnectorSummaryValidator:
    return ConnectorSummaryValidator(
        rules=[ConnectorSummaryNameLengthRule(max_length=120), ConnectorSummaryBatchSizeRangeRule(min=120, max=3600), ConnectorSummaryRequiredCurrencyRule(message="connector summary needs a value")],
    )


class ConnectorSummaryStore(Protocol):
    """Keeps connector summaries by code."""

    def find(self, code: str) -> ConnectorSummary | None: ...

    def save(self, item: ConnectorSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorSummary]: ...


@dataclass
class MemoryConnectorSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorSummary]
    order: list[str]

    def find(self, code: str) -> ConnectorSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorSummary) -> None:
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

    def list(self) -> list[ConnectorSummary]:
        out: list[ConnectorSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_summary_store() -> ConnectorSummaryStore:
    return MemoryConnectorSummaryStore(items={}, order=[])


@dataclass
class CachedConnectorSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorSummaryStore
    entries: dict[str, ConnectorSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorSummary]:
        return self.inner.list()


def new_cached_connector_summary_store(
    inner: MemoryConnectorSummaryStore,
    ttl: int,
    clock: Clock,
) -> ConnectorSummaryStore:
    return CachedConnectorSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorSummaryQuery:
    """Selects connector summaries. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorSummary) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorSummary]) -> list[ConnectorSummary]:
        matched: list[ConnectorSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_summaries(store: ConnectorSummaryStore, query: ConnectorSummaryQuery) -> list[ConnectorSummary]:
    return query.apply(store.list())


class ConnectorSummaryFactor(Protocol):
    """One step of the connector summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorSummary, value: float) -> float: ...


@dataclass
class CapConnectorSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConnectorSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConnectorSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConnectorSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConnectorSummaryEngine:
    """Runs the connector summary steps in order and keeps a trace of each."""

    steps: list[ConnectorSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorSummary) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_summary_engine() -> ConnectorSummaryEngine:
    return ConnectorSummaryEngine(
        steps=[CapConnectorSummaryAdjuster(cap=43625.0), MinimumConnectorSummaryAdjuster(minimum=36.3), PercentConnectorSummaryAdjuster(percent=-3.8), TieredConnectorSummaryAdjuster(bounds=[574.0, 1171.0, 5861.0, 9547.0], rates=[1.05, 1.16, 0.9, 0.88])],
        trace=[],
        floor=2.0,
        ceiling=15008.2,
    )


@dataclass
class ConnectorSummaryReport:
    """Totals of connector summaries by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_connector_summary_report(
    title: str,
    items: list[ConnectorSummary],
    clock: Clock,
) -> ConnectorSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def connector_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1783.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1783.0:
            break
        spent += amount
        accepted += 1
    return accepted


def connector_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_connector_summary(score: float) -> str:
    """Names the band a connector summary score falls in."""
    if score < 15.7:
        return "watch"
    if score < 44.8:
        return "medium"
    if score < 53.8:
        return "elevated"
    if score < 65.4:
        return "critical"
    return "ok"
