"""Adaptive query cost mappings: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveQueryCostMappingStatus(StrEnum):
    """Where a adaptive query cost mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveQueryCostMapping:
    """One adaptive query cost mapping, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    retries: int
    quantity: int
    priority: int
    ends_at: int
    region: str
    status: AdaptiveQueryCostMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQueryCostMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQueryCostMappingStatus) -> bool:
        match self.status:
            case AdaptiveQueryCostMappingStatus.DRAFT:
                return next_ == AdaptiveQueryCostMappingStatus.PENDING or next_ == AdaptiveQueryCostMappingStatus.SUSPENDED
            case AdaptiveQueryCostMappingStatus.PENDING:
                return next_ == AdaptiveQueryCostMappingStatus.ACTIVE or next_ == AdaptiveQueryCostMappingStatus.CLOSED
            case AdaptiveQueryCostMappingStatus.ACTIVE:
                return next_ == AdaptiveQueryCostMappingStatus.SUSPENDED
            case AdaptiveQueryCostMappingStatus.SUSPENDED:
                return next_ == AdaptiveQueryCostMappingStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveQueryCostMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive query cost mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.quantity) - float(self.ends_at), 2)

    def copy(self) -> AdaptiveQueryCostMapping:
        return AdaptiveQueryCostMapping(
            code=self.code,
            title=self.title,
            country=self.country,
            retries=self.retries,
            quantity=self.quantity,
            priority=self.priority,
            ends_at=self.ends_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_query_cost_mapping(code: str, title: str) -> AdaptiveQueryCostMapping:
    """Starts a adaptive query cost mapping in status draft."""
    return AdaptiveQueryCostMapping(
        code=code,
        title=title,
        country="",
        retries=0,
        quantity=0,
        priority=0,
        ends_at=0,
        region="",
        status=AdaptiveQueryCostMappingStatus.DRAFT,
    )


class AdaptiveQueryCostMappingRule(Protocol):
    """A rule a adaptive query cost mapping must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQueryCostMapping) -> list[str]: ...


@dataclass
class AdaptiveQueryCostMappingAllowedCountryRule:
    allowed: list[str]

    def check(self, item: AdaptiveQueryCostMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is above maximum"]
        return []


@dataclass
class AdaptiveQueryCostMappingCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryCostMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryCostMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveQueryCostMapping) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveQueryCostMappingCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveQueryCostMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveQueryCostMappingTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryCostMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryCostMappingValidator:
    """Runs every rule of a adaptive query cost mapping."""

    rules: list[AdaptiveQueryCostMappingRule]

    def validate(self, item: AdaptiveQueryCostMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveQueryCostMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQueryCostMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_query_cost_mapping_validator() -> AdaptiveQueryCostMappingValidator:
    return AdaptiveQueryCostMappingValidator(
        rules=[AdaptiveQueryCostMappingAllowedCountryRule(allowed=["batched"]), AdaptiveQueryCostMappingCodeLengthRule(max_length=80), AdaptiveQueryCostMappingPriorityRangeRule(min=16, max=120), AdaptiveQueryCostMappingCodePrefixRule(prefix="Q"), AdaptiveQueryCostMappingTitleLengthRule(max_length=3600)],
    )


class AdaptiveQueryCostMappingStore(Protocol):
    """Keeps adaptive query cost mappings by code."""

    def find(self, code: str) -> AdaptiveQueryCostMapping | None: ...

    def save(self, item: AdaptiveQueryCostMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQueryCostMapping]: ...


@dataclass
class MemoryAdaptiveQueryCostMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQueryCostMapping]
    order: list[str]

    def find(self, code: str) -> AdaptiveQueryCostMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQueryCostMapping) -> None:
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

    def list(self) -> list[AdaptiveQueryCostMapping]:
        out: list[AdaptiveQueryCostMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_query_cost_mapping_store() -> AdaptiveQueryCostMappingStore:
    return MemoryAdaptiveQueryCostMappingStore(items={}, order=[])


@dataclass
class CachedAdaptiveQueryCostMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQueryCostMappingStore
    entries: dict[str, AdaptiveQueryCostMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQueryCostMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQueryCostMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQueryCostMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQueryCostMapping]:
        return self.inner.list()


def new_cached_adaptive_query_cost_mapping_store(
    inner: MemoryAdaptiveQueryCostMappingStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQueryCostMappingStore:
    return CachedAdaptiveQueryCostMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQueryCostMappingQuery:
    """Selects adaptive query cost mappings. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQueryCostMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQueryCostMapping]) -> list[AdaptiveQueryCostMapping]:
        matched: list[AdaptiveQueryCostMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_query_cost_mappings(
    store: AdaptiveQueryCostMappingStore,
    query: AdaptiveQueryCostMappingQuery,
) -> list[AdaptiveQueryCostMapping]:
    return query.apply(store.list())


@dataclass
class AdaptiveQueryCostMappingReport:
    """Totals of adaptive query cost mappings by country."""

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


def build_adaptive_query_cost_mapping_report(
    title: str,
    items: list[AdaptiveQueryCostMapping],
    clock: Clock,
) -> AdaptiveQueryCostMappingReport:
    groups: dict[str, list[AdaptiveQueryCostMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveQueryCostMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return AdaptiveQueryCostMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_adaptive_query_cost_mapping(score: float) -> str:
    """Names the band a adaptive query cost mapping score falls in."""
    if score < 83.9:
        return "critical"
    if score < 92.2:
        return "high"
    if score < 99.9:
        return "medium"
    return "minimal"


def probe_adaptive_query_cost_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-query-cost-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
