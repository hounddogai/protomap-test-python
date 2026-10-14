"""Query plan targets: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.measure_schedule.measure_request import measure_request_bucket
from acme_data.domains.semantic.measure.measure_schedule.pending_measure_schedule import PendingMeasureSchedule
from acme_data.domains.semantic.query_plan.request.pending_query_plan_agreement import PendingQueryPlanAgreement
from acme_data.domains.semantic.query_plan.request.regional_query_plan_batch import (
    classify_regional_query_plan_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanTargetStatus(StrEnum):
    """Where a query plan target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QueryPlanTarget:
    """The record of a query plan target and its current status."""

    code: str
    title: str
    tags: list[str]
    maximum: float
    segment: str
    reviewer: str
    country: str
    external_ref: str
    timezone: str
    schema_version: int
    model_id: str
    status: QueryPlanTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QueryPlanTargetStatus) -> bool:
        match self.status:
            case QueryPlanTargetStatus.PROPOSED:
                return next_ == QueryPlanTargetStatus.APPROVED or next_ == QueryPlanTargetStatus.REJECTED
            case QueryPlanTargetStatus.APPROVED:
                match next_:
                    case QueryPlanTargetStatus.REJECTED | QueryPlanTargetStatus.WITHDRAWN:
                        return True
                return False
            case QueryPlanTargetStatus.REJECTED:
                return next_ == QueryPlanTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: QueryPlanTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'query plan target'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.schema_version) + self.maximum, 2)

    def copy(self) -> QueryPlanTarget:
        return QueryPlanTarget(
            code=self.code,
            title=self.title,
            tags=self.tags,
            maximum=self.maximum,
            segment=self.segment,
            reviewer=self.reviewer,
            country=self.country,
            external_ref=self.external_ref,
            timezone=self.timezone,
            schema_version=self.schema_version,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_query_plan_target(code: str, title: str) -> QueryPlanTarget:
    """Starts a query plan target in status proposed."""
    return QueryPlanTarget(
        code=code,
        title=title,
        tags=[],
        maximum=0.0,
        segment="",
        reviewer="",
        country="",
        external_ref="",
        timezone="",
        schema_version=0,
        model_id="",
        status=QueryPlanTargetStatus.PROPOSED,
    )


class QueryPlanTargetStore(Protocol):
    """Keeps query plan targets by code."""

    def find(self, code: str) -> QueryPlanTarget | None: ...

    def save(self, item: QueryPlanTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanTarget]: ...


@dataclass
class MemoryQueryPlanTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanTarget]
    order: list[str]

    def find(self, code: str) -> QueryPlanTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanTarget) -> None:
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

    def list(self) -> list[QueryPlanTarget]:
        out: list[QueryPlanTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_target_store() -> QueryPlanTargetStore:
    return MemoryQueryPlanTargetStore(items={}, order=[])


@dataclass
class CachedQueryPlanTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanTargetStore
    entries: dict[str, QueryPlanTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanTarget]:
        return self.inner.list()


def new_cached_query_plan_target_store(
    inner: MemoryQueryPlanTargetStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanTargetStore:
    return CachedQueryPlanTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanTargetQuery:
    """Selects query plan targets. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanTarget]) -> list[QueryPlanTarget]:
        matched: list[QueryPlanTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_targets(store: QueryPlanTargetStore, query: QueryPlanTargetQuery) -> list[QueryPlanTarget]:
    return query.apply(store.list())


class QueryPlanTargetFactor(Protocol):
    """One step of the query plan target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanTarget, value: float) -> float: ...


@dataclass
class FlaggedQueryPlanTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentQueryPlanTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanTargetSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: QueryPlanTarget, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class QueryPlanTargetEngine:
    """Runs the query plan target steps in order and keeps a trace of each."""

    steps: list[QueryPlanTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanTarget) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[QueryPlanTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_target_engine(flags: Registry) -> QueryPlanTargetEngine:
    return QueryPlanTargetEngine(
        steps=[FlaggedQueryPlanTargetAdjuster(flags=flags, flag="query-plan-target-tiered", percent=9.7), TieredQueryPlanTargetAdjuster(bounds=[1991.0, 4656.0, 8091.0, 9292.0], rates=[1.01, 1.18, 1.06, 1.13]), PercentQueryPlanTargetAdjuster(percent=21.1), QueryPlanTargetSchemaVersionOffsetAdjuster(weight=0.39)],
        trace=[],
        floor=3.0,
        ceiling=41028.5,
    )


@dataclass
class QueryPlanTargetView:
    """How screens and exports show a query plan target."""

    code: str
    title: str
    maximum: str
    segment: str
    reviewer: str
    country_text: str
    external_ref_text: str
    timezone: str
    schema_version_text: str
    model_id: str
    status_label: str


def to_query_plan_target_view(item: QueryPlanTarget) -> QueryPlanTargetView:
    return QueryPlanTargetView(
        code=item.code,
        title=item.title,
        maximum=format(item.maximum, ".2f"),
        segment=item.segment,
        reviewer=item.reviewer,
        country_text=item.country,
        external_ref_text=item.external_ref,
        timezone=truncate(item.timezone, 64),
        schema_version_text=str(item.schema_version),
        model_id=truncate(item.model_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_target_views(items: list[QueryPlanTarget]) -> list[QueryPlanTargetView]:
    views: list[QueryPlanTargetView] = []
    for item in items:
        views.append(to_query_plan_target_view(item))
    return views


def sum_query_plan_target_view(view: QueryPlanTargetView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_maximum + float(parsed_schema_version)


@dataclass
class QueryPlanTargetReport:
    """Totals of query plan targets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_query_plan_target_report(title: str, items: list[QueryPlanTarget], clock: Clock) -> QueryPlanTargetReport:
    groups: dict[str, list[QueryPlanTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return QueryPlanTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_plan_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def query_plan_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_query_plan_agreements_for_target(items: list[PendingQueryPlanAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_query_plan_targets_from_agreement(items: list[PendingQueryPlanAgreement]) -> list[QueryPlanTarget]:
    out: list[QueryPlanTarget] = []
    for item in items:
        derived = new_query_plan_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_query_plan_target(item: QueryPlanTarget) -> str:
    return classify_regional_query_plan_batch(item.effective_total())


def summarize_pending_measure_schedules_for_target(items: list[PendingMeasureSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_query_plan_targets_from_schedule(items: list[PendingMeasureSchedule]) -> list[QueryPlanTarget]:
    out: list[QueryPlanTarget] = []
    for item in items:
        derived = new_query_plan_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_query_plan_target(item: QueryPlanTarget) -> str:
    return measure_request_bucket(item.effective_total())
