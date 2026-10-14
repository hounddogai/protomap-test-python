"""Query cost manifests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class QueryCostManifestStatus(StrEnum):
    """Where a query cost manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryCostManifest:
    """The record of a query cost manifest and its current status."""

    code: str
    name: str
    column: str
    source: str
    starts_at: int
    ratio: float
    approved: bool
    country: str
    status: QueryCostManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryCostManifestStatus) -> bool:
        match self.status:
            case QueryCostManifestStatus.PLANNED:
                match next_:
                    case QueryCostManifestStatus.CANCELLED:
                        return True
                return False
            case QueryCostManifestStatus.SCHEDULED:
                match next_:
                    case QueryCostManifestStatus.CANCELLED:
                        return True
                return False
            case QueryCostManifestStatus.IN_PROGRESS:
                match next_:
                    case QueryCostManifestStatus.CANCELLED:
                        return True
                return False
            case QueryCostManifestStatus.COMPLETED:
                return next_ == QueryCostManifestStatus.CANCELLED
        return False

    def move_to(self, next_: QueryCostManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'query cost manifest'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.ratio - float(self.starts_at), 2)

    def copy(self) -> QueryCostManifest:
        return QueryCostManifest(
            code=self.code,
            name=self.name,
            column=self.column,
            source=self.source,
            starts_at=self.starts_at,
            ratio=self.ratio,
            approved=self.approved,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_cost_manifest(code: str, name: str) -> QueryCostManifest:
    """Starts a query cost manifest in status planned."""
    return QueryCostManifest(
        code=code,
        name=name,
        column="",
        source="",
        starts_at=0,
        ratio=0.0,
        approved=False,
        country="",
        status=QueryCostManifestStatus.PLANNED,
    )


class QueryCostManifestRule(Protocol):
    """A rule a query cost manifest must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostManifest) -> list[str]: ...


@dataclass
class QueryCostManifestApprovedGuardRule:
    limit: int

    def check(self, item: QueryCostManifest) -> list[str]:
        if item.approved and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class QueryCostManifestAllowedNameRule:
    allowed: list[str]

    def check(self, item: QueryCostManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class QueryCostManifestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostManifest) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostManifestRatioRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostManifest) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostManifestValidator:
    """Runs every rule of a query cost manifest."""

    rules: list[QueryCostManifestRule]

    def validate(self, item: QueryCostManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_manifest_validator() -> QueryCostManifestValidator:
    return QueryCostManifestValidator(
        rules=[QueryCostManifestApprovedGuardRule(limit=255), QueryCostManifestAllowedNameRule(allowed=["pending", "lenient"]), QueryCostManifestStartsAtRangeRule(min=1000, max=86400), QueryCostManifestRatioRangeRule(min=5.4, max=4608.9)],
    )


class QueryCostManifestStore(Protocol):
    """Keeps query cost manifests by code."""

    def find(self, code: str) -> QueryCostManifest | None: ...

    def save(self, item: QueryCostManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostManifest]: ...


@dataclass
class MemoryQueryCostManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostManifest]
    order: list[str]

    def find(self, code: str) -> QueryCostManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostManifest) -> None:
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

    def list(self) -> list[QueryCostManifest]:
        out: list[QueryCostManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_manifest_store() -> QueryCostManifestStore:
    return MemoryQueryCostManifestStore(items={}, order=[])


@dataclass
class CachedQueryCostManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostManifestStore
    entries: dict[str, QueryCostManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostManifest]:
        return self.inner.list()


def new_cached_query_cost_manifest_store(
    inner: MemoryQueryCostManifestStore,
    ttl: int,
    clock: Clock,
) -> QueryCostManifestStore:
    return CachedQueryCostManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostManifestQuery:
    """Selects query cost manifests. Empty fields match all."""

    source: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostManifest]) -> list[QueryCostManifest]:
        matched: list[QueryCostManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_manifests(
    store: QueryCostManifestStore,
    query: QueryCostManifestQuery,
) -> list[QueryCostManifest]:
    return query.apply(store.list())


def query_cost_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_query_cost_manifest_code(code: str) -> str:
    """Puts a query cost manifest code in its canonical QCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCM-"):
        return clean
    return f"QCM-{clean.replace(' ', '-')}"
