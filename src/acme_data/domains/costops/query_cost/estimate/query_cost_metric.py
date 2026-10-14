"""Query cost metrics: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostMetricStatus(StrEnum):
    """Where a query cost metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryCostMetric:
    """The record of a query cost metric and its current status."""

    code: str
    title: str
    contact_email: str
    name: str
    bytes_scanned: int
    attempts: int
    drift: float
    sample_rate: float
    version: int
    status: QueryCostMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryCostMetricStatus) -> bool:
        match self.status:
            case QueryCostMetricStatus.NEW:
                match next_:
                    case QueryCostMetricStatus.QUEUED | QueryCostMetricStatus.RUNNING:
                        return True
                return False
            case QueryCostMetricStatus.QUEUED:
                match next_:
                    case QueryCostMetricStatus.RUNNING:
                        return True
                return False
            case QueryCostMetricStatus.RUNNING:
                return next_ == QueryCostMetricStatus.DONE or next_ == QueryCostMetricStatus.FAILED
            case QueryCostMetricStatus.DONE:
                match next_:
                    case QueryCostMetricStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.version) * float(self.attempts), 2)

    def copy(self) -> QueryCostMetric:
        return QueryCostMetric(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            drift=self.drift,
            sample_rate=self.sample_rate,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_metric(code: str, title: str) -> QueryCostMetric:
    """Starts a query cost metric in status new."""
    return QueryCostMetric(
        code=code,
        title=title,
        contact_email="",
        name="",
        bytes_scanned=0,
        attempts=0,
        drift=0.0,
        sample_rate=0.0,
        version=0,
        status=QueryCostMetricStatus.NEW,
    )


class QueryCostMetricRule(Protocol):
    """A rule a query cost metric must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostMetric) -> list[str]: ...


@dataclass
class QueryCostMetricTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMetricNameLengthRule:
    max_length: int

    def check(self, item: QueryCostMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMetricCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMetricValidator:
    """Runs every rule of a query cost metric."""

    rules: list[QueryCostMetricRule]

    def validate(self, item: QueryCostMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_metric_validator() -> QueryCostMetricValidator:
    return QueryCostMetricValidator(
        rules=[QueryCostMetricTitleLengthRule(max_length=16), QueryCostMetricNameLengthRule(max_length=1000), QueryCostMetricCodeLengthRule(max_length=3600)],
    )


class QueryCostMetricStore(Protocol):
    """Keeps query cost metrics by code."""

    def find(self, code: str) -> QueryCostMetric | None: ...

    def save(self, item: QueryCostMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostMetric]: ...


@dataclass
class MemoryQueryCostMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostMetric]
    order: list[str]

    def find(self, code: str) -> QueryCostMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostMetric) -> None:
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

    def list(self) -> list[QueryCostMetric]:
        out: list[QueryCostMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_metric_store() -> QueryCostMetricStore:
    return MemoryQueryCostMetricStore(items={}, order=[])


@dataclass
class CachedQueryCostMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostMetricStore
    entries: dict[str, QueryCostMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostMetric]:
        return self.inner.list()


def new_cached_query_cost_metric_store(
    inner: MemoryQueryCostMetricStore,
    ttl: int,
    clock: Clock,
) -> QueryCostMetricStore:
    return CachedQueryCostMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostMetricQuery:
    """Selects query cost metrics. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostMetric]) -> list[QueryCostMetric]:
        matched: list[QueryCostMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_metrics(store: QueryCostMetricStore, query: QueryCostMetricQuery) -> list[QueryCostMetric]:
    return query.apply(store.list())


@dataclass
class QueryCostMetricView:
    """How screens and exports show a query cost metric."""

    code: str
    title: str
    contact_email_text: str
    name: str
    bytes_scanned: str
    attempts: str
    drift: str
    sample_rate: str
    version_text: str
    status_label: str


def to_query_cost_metric_view(item: QueryCostMetric) -> QueryCostMetricView:
    return QueryCostMetricView(
        code=item.code,
        title=truncate(item.title, 40),
        contact_email_text=item.contact_email,
        name=item.name,
        bytes_scanned=str(item.bytes_scanned),
        attempts=str(item.attempts),
        drift=format(item.drift, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_metric_views(items: list[QueryCostMetric]) -> list[QueryCostMetricView]:
    views: list[QueryCostMetricView] = []
    for item in items:
        views.append(to_query_cost_metric_view(item))
    return views


def sum_query_cost_metric_view(view: QueryCostMetricView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_attempts = int(view.attempts)
    parsed_drift = float(view.drift)
    return float(parsed_bytes_scanned) + float(parsed_attempts) + parsed_drift


@dataclass
class QueryCostMetricReport:
    """Totals of query cost metrics by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_query_cost_metric_report(title: str, items: list[QueryCostMetric], clock: Clock) -> QueryCostMetricReport:
    groups: dict[str, list[QueryCostMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return QueryCostMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_cost_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2479.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2479.0:
            break
        spent += amount
        accepted += 1
    return accepted


def query_cost_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
