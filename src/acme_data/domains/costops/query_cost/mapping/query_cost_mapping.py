"""Query cost mappings: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.checkpoint.idle_cluster_adjustment import (
    classify_idle_cluster_adjustment,
)
from acme_data.domains.costops.idle_cluster.checkpoint.manual_idle_cluster_checkpoint import (
    ManualIdleClusterCheckpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostMappingStatus(StrEnum):
    """Where a query cost mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QueryCostMapping:
    """A query cost mapping. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    segment: str
    null_ratio: float
    dataset_id: str
    active: bool
    status: QueryCostMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QueryCostMappingStatus) -> bool:
        match self.status:
            case QueryCostMappingStatus.PROPOSED:
                return next_ == QueryCostMappingStatus.APPROVED
            case QueryCostMappingStatus.APPROVED:
                match next_:
                    case QueryCostMappingStatus.WITHDRAWN:
                        return True
                return False
            case QueryCostMappingStatus.REJECTED:
                return next_ == QueryCostMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: QueryCostMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) - self.null_ratio, 2)

    def copy(self) -> QueryCostMapping:
        return QueryCostMapping(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            segment=self.segment,
            null_ratio=self.null_ratio,
            dataset_id=self.dataset_id,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_query_cost_mapping(code: str, label: str) -> QueryCostMapping:
    """Starts a query cost mapping in status proposed."""
    return QueryCostMapping(
        code=code,
        label=label,
        sequence=0,
        segment="",
        null_ratio=0.0,
        dataset_id="",
        active=False,
        status=QueryCostMappingStatus.PROPOSED,
    )


class QueryCostMappingRule(Protocol):
    """A rule a query cost mapping must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostMapping) -> list[str]: ...


@dataclass
class QueryCostMappingRequiredLabelRule:
    message: str

    def check(self, item: QueryCostMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostMappingLabelLengthRule:
    max_length: int

    def check(self, item: QueryCostMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMappingNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostMapping) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostMappingDatasetIdLengthRule:
    max_length: int

    def check(self, item: QueryCostMapping) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMappingRequiredSegmentRule:
    message: str

    def check(self, item: QueryCostMapping) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostMappingAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: QueryCostMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is below minimum"]
        return []


@dataclass
class QueryCostMappingValidator:
    """Runs every rule of a query cost mapping."""

    rules: list[QueryCostMappingRule]

    def validate(self, item: QueryCostMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_mapping_validator() -> QueryCostMappingValidator:
    return QueryCostMappingValidator(
        rules=[QueryCostMappingRequiredLabelRule(message="query cost mapping needs an entry"), QueryCostMappingLabelLengthRule(max_length=3600), QueryCostMappingNullRatioRangeRule(min=1.7, max=940.8), QueryCostMappingDatasetIdLengthRule(max_length=64), QueryCostMappingRequiredSegmentRule(message="query cost mapping needs an entry"), QueryCostMappingAllowedSegmentRule(allowed=["manual"])],
    )


class QueryCostMappingStore(Protocol):
    """Keeps query cost mappings by code."""

    def find(self, code: str) -> QueryCostMapping | None: ...

    def save(self, item: QueryCostMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostMapping]: ...


@dataclass
class MemoryQueryCostMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostMapping]
    order: list[str]

    def find(self, code: str) -> QueryCostMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostMapping) -> None:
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

    def list(self) -> list[QueryCostMapping]:
        out: list[QueryCostMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_mapping_store() -> QueryCostMappingStore:
    return MemoryQueryCostMappingStore(items={}, order=[])


@dataclass
class CachedQueryCostMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostMappingStore
    entries: dict[str, QueryCostMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostMapping]:
        return self.inner.list()


def new_cached_query_cost_mapping_store(
    inner: MemoryQueryCostMappingStore,
    ttl: int,
    clock: Clock,
) -> QueryCostMappingStore:
    return CachedQueryCostMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostMappingQuery:
    """Selects query cost mappings. Empty fields match all."""

    segment: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostMapping) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostMapping]) -> list[QueryCostMapping]:
        matched: list[QueryCostMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_mappings(store: QueryCostMappingStore, query: QueryCostMappingQuery) -> list[QueryCostMapping]:
    return query.apply(store.list())


@dataclass
class QueryCostMappingView:
    """How screens and exports show a query cost mapping."""

    code: str
    label: str
    sequence: str
    segment: str
    null_ratio: str
    dataset_id: str
    active: str
    status_label: str


def to_query_cost_mapping_view(item: QueryCostMapping) -> QueryCostMappingView:
    return QueryCostMappingView(
        code=truncate(item.code, 40),
        label=item.label,
        sequence=str(item.sequence),
        segment=item.segment,
        null_ratio=format(item.null_ratio, ".2f"),
        dataset_id=truncate(item.dataset_id, 64),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_mapping_views(items: list[QueryCostMapping]) -> list[QueryCostMappingView]:
    views: list[QueryCostMappingView] = []
    for item in items:
        views.append(to_query_cost_mapping_view(item))
    return views


def sum_query_cost_mapping_view(view: QueryCostMappingView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_sequence) + parsed_null_ratio


@dataclass
class QueryCostMappingReport:
    """Totals of query cost mappings by segment."""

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


def build_query_cost_mapping_report(
    title: str,
    items: list[QueryCostMapping],
    clock: Clock,
) -> QueryCostMappingReport:
    groups: dict[str, list[QueryCostMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return QueryCostMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryCostMappingWorkflow:
    """Moves query cost mappings through their life cycle and keeps a journal of what it did."""

    store: QueryCostMappingStore
    validator: QueryCostMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_cost_mapping_workflow(store: QueryCostMappingStore, clock: Clock) -> QueryCostMappingWorkflow:
    return QueryCostMappingWorkflow(
        store=store,
        validator=default_query_cost_mapping_validator(),
        clock=clock,
        journal=[],
    )


def query_cost_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5530.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5530.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_query_cost_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def query_cost_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_manual_idle_cluster_checkpoints_for_mapping(
    items: list[ManualIdleClusterCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_query_cost_mappings_from_checkpoint(items: list[ManualIdleClusterCheckpoint]) -> list[QueryCostMapping]:
    out: list[QueryCostMapping] = []
    for item in items:
        derived = new_query_cost_mapping(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_query_cost_mapping(item: QueryCostMapping) -> str:
    return classify_idle_cluster_adjustment(item.projected_exposure())
