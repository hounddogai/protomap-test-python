"""Weighted cache entry allocations: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedCacheEntryAllocationStatus(StrEnum):
    """Where a weighted cache entry allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedCacheEntryAllocation:
    """One weighted cache entry allocation, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    external_ref: str
    revision: int
    status: WeightedCacheEntryAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCacheEntryAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedCacheEntryAllocationStatus) -> bool:
        match self.status:
            case WeightedCacheEntryAllocationStatus.CREATED:
                return next_ == WeightedCacheEntryAllocationStatus.VALIDATED or next_ == WeightedCacheEntryAllocationStatus.RETIRED
            case WeightedCacheEntryAllocationStatus.VALIDATED:
                return next_ == WeightedCacheEntryAllocationStatus.PUBLISHED
            case WeightedCacheEntryAllocationStatus.PUBLISHED:
                match next_:
                    case WeightedCacheEntryAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCacheEntryAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cache entry allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'weighted cache entry allocation'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.revision) + float(self.created_at), 2)

    def copy(self) -> WeightedCacheEntryAllocation:
        return WeightedCacheEntryAllocation(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            external_ref=self.external_ref,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_cache_entry_allocation(code: str, label: str) -> WeightedCacheEntryAllocation:
    """Starts a weighted cache entry allocation in status created."""
    return WeightedCacheEntryAllocation(
        code=code,
        label=label,
        created_at=0,
        external_ref="",
        revision=0,
        status=WeightedCacheEntryAllocationStatus.CREATED,
    )


class WeightedCacheEntryAllocationRule(Protocol):
    """A rule a weighted cache entry allocation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCacheEntryAllocation) -> list[str]: ...


@dataclass
class WeightedCacheEntryAllocationCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCacheEntryAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCacheEntryAllocationExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedCacheEntryAllocation) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCacheEntryAllocationCodePrefixRule:
    prefix: str

    def check(self, item: WeightedCacheEntryAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedCacheEntryAllocationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedCacheEntryAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class WeightedCacheEntryAllocationRequiredExternalRefRule:
    message: str

    def check(self, item: WeightedCacheEntryAllocation) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCacheEntryAllocationValidator:
    """Runs every rule of a weighted cache entry allocation."""

    rules: list[WeightedCacheEntryAllocationRule]

    def validate(self, item: WeightedCacheEntryAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCacheEntryAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCacheEntryAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cache_entry_allocation_validator() -> WeightedCacheEntryAllocationValidator:
    return WeightedCacheEntryAllocationValidator(
        rules=[WeightedCacheEntryAllocationCodeLengthRule(max_length=255), WeightedCacheEntryAllocationExternalRefLengthRule(max_length=255), WeightedCacheEntryAllocationCodePrefixRule(prefix="X"), WeightedCacheEntryAllocationAllowedLabelRule(allowed=["primary"]), WeightedCacheEntryAllocationRequiredExternalRefRule(message="weighted cache entry allocation needs this field")],
    )


class WeightedCacheEntryAllocationStore(Protocol):
    """Keeps weighted cache entry allocations by code."""

    def find(self, code: str) -> WeightedCacheEntryAllocation | None: ...

    def save(self, item: WeightedCacheEntryAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCacheEntryAllocation]: ...


@dataclass
class MemoryWeightedCacheEntryAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCacheEntryAllocation]
    order: list[str]

    def find(self, code: str) -> WeightedCacheEntryAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCacheEntryAllocation) -> None:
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

    def list(self) -> list[WeightedCacheEntryAllocation]:
        out: list[WeightedCacheEntryAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cache_entry_allocation_store() -> WeightedCacheEntryAllocationStore:
    return MemoryWeightedCacheEntryAllocationStore(items={}, order=[])


@dataclass
class CachedWeightedCacheEntryAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCacheEntryAllocationStore
    entries: dict[str, WeightedCacheEntryAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCacheEntryAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCacheEntryAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCacheEntryAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCacheEntryAllocation]:
        return self.inner.list()


def new_cached_weighted_cache_entry_allocation_store(
    inner: MemoryWeightedCacheEntryAllocationStore,
    ttl: int,
    clock: Clock,
) -> WeightedCacheEntryAllocationStore:
    return CachedWeightedCacheEntryAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCacheEntryAllocationQuery:
    """Selects weighted cache entry allocations. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCacheEntryAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCacheEntryAllocation]) -> list[WeightedCacheEntryAllocation]:
        matched: list[WeightedCacheEntryAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cache_entry_allocations(
    store: WeightedCacheEntryAllocationStore,
    query: WeightedCacheEntryAllocationQuery,
) -> list[WeightedCacheEntryAllocation]:
    return query.apply(store.list())


@dataclass
class WeightedCacheEntryAllocationView:
    """How screens and exports show a weighted cache entry allocation."""

    code: str
    label: str
    created_at_text: str
    external_ref: str
    revision: str
    status_label: str


def to_weighted_cache_entry_allocation_view(item: WeightedCacheEntryAllocation) -> WeightedCacheEntryAllocationView:
    return WeightedCacheEntryAllocationView(
        code=truncate(item.code, 40),
        label=item.label,
        created_at_text=str(item.created_at),
        external_ref=item.external_ref,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cache_entry_allocation_views(
    items: list[WeightedCacheEntryAllocation],
) -> list[WeightedCacheEntryAllocationView]:
    views: list[WeightedCacheEntryAllocationView] = []
    for item in items:
        views.append(to_weighted_cache_entry_allocation_view(item))
    return views


def sum_weighted_cache_entry_allocation_view(view: WeightedCacheEntryAllocationView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_revision = int(view.revision)
    return float(parsed_created_at) + float(parsed_revision)


@dataclass
class WeightedCacheEntryAllocationReport:
    """Totals of weighted cache entry allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_cache_entry_allocation_report(
    title: str,
    items: list[WeightedCacheEntryAllocation],
    clock: Clock,
) -> WeightedCacheEntryAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCacheEntryAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_cache_entry_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_weighted_cache_entry_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
