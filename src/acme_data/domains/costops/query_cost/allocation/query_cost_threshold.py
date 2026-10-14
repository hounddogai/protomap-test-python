"""Query cost thresholds: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostThresholdStatus(StrEnum):
    """Where a query cost threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryCostThreshold:
    """The record of a query cost threshold and its current status."""

    code: str
    label: str
    column: str
    timezone: str
    partition: str
    ratio: float
    region: str
    locale: str
    source: str
    notes: str
    updated_at: int
    status: QueryCostThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryCostThresholdStatus) -> bool:
        match self.status:
            case QueryCostThresholdStatus.IDLE:
                match next_:
                    case QueryCostThresholdStatus.READY | QueryCostThresholdStatus.DRAINING:
                        return True
                return False
            case QueryCostThresholdStatus.WARMING:
                return next_ == QueryCostThresholdStatus.DRAINING
            case QueryCostThresholdStatus.READY:
                match next_:
                    case QueryCostThresholdStatus.DRAINING:
                        return True
                return False
            case QueryCostThresholdStatus.DRAINING:
                match next_:
                    case QueryCostThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.updated_at) * self.ratio, 2)

    def copy(self) -> QueryCostThreshold:
        return QueryCostThreshold(
            code=self.code,
            label=self.label,
            column=self.column,
            timezone=self.timezone,
            partition=self.partition,
            ratio=self.ratio,
            region=self.region,
            locale=self.locale,
            source=self.source,
            notes=self.notes,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_query_cost_threshold(code: str, label: str) -> QueryCostThreshold:
    """Starts a query cost threshold in status idle."""
    return QueryCostThreshold(
        code=code,
        label=label,
        column="",
        timezone="",
        partition="",
        ratio=0.0,
        region="",
        locale="",
        source="",
        notes="",
        updated_at=0,
        status=QueryCostThresholdStatus.IDLE,
    )


class QueryCostThresholdRule(Protocol):
    """A rule a query cost threshold must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostThreshold) -> list[str]: ...


@dataclass
class QueryCostThresholdLabelLengthRule:
    max_length: int

    def check(self, item: QueryCostThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostThresholdCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostThresholdAllowedNotesRule:
    allowed: list[str]

    def check(self, item: QueryCostThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is duplicated"]
        return []


@dataclass
class QueryCostThresholdTimezoneLengthRule:
    max_length: int

    def check(self, item: QueryCostThreshold) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostThresholdValidator:
    """Runs every rule of a query cost threshold."""

    rules: list[QueryCostThresholdRule]

    def validate(self, item: QueryCostThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_threshold_validator() -> QueryCostThresholdValidator:
    return QueryCostThresholdValidator(
        rules=[QueryCostThresholdLabelLengthRule(max_length=16), QueryCostThresholdCodeLengthRule(max_length=3600), QueryCostThresholdAllowedNotesRule(allowed=[]), QueryCostThresholdTimezoneLengthRule(max_length=120)],
    )


class QueryCostThresholdStore(Protocol):
    """Keeps query cost thresholds by code."""

    def find(self, code: str) -> QueryCostThreshold | None: ...

    def save(self, item: QueryCostThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostThreshold]: ...


@dataclass
class MemoryQueryCostThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostThreshold]
    order: list[str]

    def find(self, code: str) -> QueryCostThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostThreshold) -> None:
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

    def list(self) -> list[QueryCostThreshold]:
        out: list[QueryCostThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_threshold_store() -> QueryCostThresholdStore:
    return MemoryQueryCostThresholdStore(items={}, order=[])


@dataclass
class CachedQueryCostThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostThresholdStore
    entries: dict[str, QueryCostThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostThreshold]:
        return self.inner.list()


def new_cached_query_cost_threshold_store(
    inner: MemoryQueryCostThresholdStore,
    ttl: int,
    clock: Clock,
) -> QueryCostThresholdStore:
    return CachedQueryCostThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostThresholdQuery:
    """Selects query cost thresholds. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostThreshold]) -> list[QueryCostThreshold]:
        matched: list[QueryCostThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_thresholds(
    store: QueryCostThresholdStore,
    query: QueryCostThresholdQuery,
) -> list[QueryCostThreshold]:
    return query.apply(store.list())


@dataclass
class QueryCostThresholdView:
    """How screens and exports show a query cost threshold."""

    code_text: str
    label_text: str
    column: str
    timezone: str
    partition_text: str
    ratio_text: str
    region_text: str
    locale: str
    source_text: str
    notes: str
    updated_at_text: str
    status_label: str


def to_query_cost_threshold_view(item: QueryCostThreshold) -> QueryCostThresholdView:
    return QueryCostThresholdView(
        code_text=item.code,
        label_text=item.label,
        column=item.column,
        timezone=item.timezone,
        partition_text=truncate(item.partition, 80),
        ratio_text=format(item.ratio, ".2f"),
        region_text=truncate(item.region, 40),
        locale=item.locale,
        source_text=item.source,
        notes=item.notes,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_threshold_views(items: list[QueryCostThreshold]) -> list[QueryCostThresholdView]:
    views: list[QueryCostThresholdView] = []
    for item in items:
        views.append(to_query_cost_threshold_view(item))
    return views


def sum_query_cost_threshold_view(view: QueryCostThresholdView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_ratio + float(parsed_updated_at)


def query_cost_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_query_cost_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_query_cost_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
