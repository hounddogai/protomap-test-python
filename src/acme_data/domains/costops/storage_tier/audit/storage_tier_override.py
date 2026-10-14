"""Storage tier overrides: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.checkpoint.idle_cluster_adjustment import (
    IdleClusterAdjustment,
    idle_cluster_adjustment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierOverrideStatus(StrEnum):
    """Where a storage tier override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StorageTierOverride:
    """A storage tier override as the storage tier team keeps it."""

    code: str
    label: str
    category: str
    currency: str
    ends_at: int
    name: str
    attempts: int
    version: int
    feature_name: str
    summary: str
    budget: float
    status: StorageTierOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StorageTierOverrideStatus) -> bool:
        match self.status:
            case StorageTierOverrideStatus.DRAFT:
                return next_ == StorageTierOverrideStatus.ACTIVE
            case StorageTierOverrideStatus.PENDING:
                return next_ == StorageTierOverrideStatus.ACTIVE or next_ == StorageTierOverrideStatus.CLOSED
            case StorageTierOverrideStatus.ACTIVE:
                match next_:
                    case StorageTierOverrideStatus.SUSPENDED | StorageTierOverrideStatus.CLOSED:
                        return True
                return False
            case StorageTierOverrideStatus.SUSPENDED:
                match next_:
                    case StorageTierOverrideStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'storage tier override'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.attempts) + float(self.ends_at), 2)

    def copy(self) -> StorageTierOverride:
        return StorageTierOverride(
            code=self.code,
            label=self.label,
            category=self.category,
            currency=self.currency,
            ends_at=self.ends_at,
            name=self.name,
            attempts=self.attempts,
            version=self.version,
            feature_name=self.feature_name,
            summary=self.summary,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_storage_tier_override(code: str, label: str) -> StorageTierOverride:
    """Starts a storage tier override in status draft."""
    return StorageTierOverride(
        code=code,
        label=label,
        category="",
        currency="",
        ends_at=0,
        name="",
        attempts=0,
        version=0,
        feature_name="",
        summary="",
        budget=0.0,
        status=StorageTierOverrideStatus.DRAFT,
    )


class StorageTierOverrideRule(Protocol):
    """A rule a storage tier override must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierOverride) -> list[str]: ...


@dataclass
class StorageTierOverrideCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierOverrideCategoryLengthRule:
    max_length: int

    def check(self, item: StorageTierOverride) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierOverrideRequiredCategoryRule:
    message: str

    def check(self, item: StorageTierOverride) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierOverrideCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierOverrideValidator:
    """Runs every rule of a storage tier override."""

    rules: list[StorageTierOverrideRule]

    def validate(self, item: StorageTierOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_override_validator() -> StorageTierOverrideValidator:
    return StorageTierOverrideValidator(
        rules=[StorageTierOverrideCodePrefixRule(prefix="ACM"), StorageTierOverrideCategoryLengthRule(max_length=3600), StorageTierOverrideRequiredCategoryRule(message="storage tier override needs an entry"), StorageTierOverrideCodeLengthRule(max_length=32)],
    )


class StorageTierOverrideStore(Protocol):
    """Keeps storage tier overrides by code."""

    def find(self, code: str) -> StorageTierOverride | None: ...

    def save(self, item: StorageTierOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierOverride]: ...


@dataclass
class MemoryStorageTierOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierOverride]
    order: list[str]

    def find(self, code: str) -> StorageTierOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierOverride) -> None:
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

    def list(self) -> list[StorageTierOverride]:
        out: list[StorageTierOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_override_store() -> StorageTierOverrideStore:
    return MemoryStorageTierOverrideStore(items={}, order=[])


@dataclass
class CachedStorageTierOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierOverrideStore
    entries: dict[str, StorageTierOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierOverride]:
        return self.inner.list()


def new_cached_storage_tier_override_store(
    inner: MemoryStorageTierOverrideStore,
    ttl: int,
    clock: Clock,
) -> StorageTierOverrideStore:
    return CachedStorageTierOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierOverrideQuery:
    """Selects storage tier overrides. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierOverride]) -> list[StorageTierOverride]:
        matched: list[StorageTierOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_overrides(
    store: StorageTierOverrideStore,
    query: StorageTierOverrideQuery,
) -> list[StorageTierOverride]:
    return query.apply(store.list())


@dataclass
class StorageTierOverrideView:
    """How screens and exports show a storage tier override."""

    code_text: str
    label: str
    category: str
    currency: str
    ends_at_text: str
    name: str
    attempts: str
    version_text: str
    feature_name_text: str
    summary_text: str
    budget: str
    status_label: str


def to_storage_tier_override_view(item: StorageTierOverride) -> StorageTierOverrideView:
    return StorageTierOverrideView(
        code_text=truncate(item.code, 120),
        label=item.label,
        category=item.category,
        currency=truncate(item.currency, 80),
        ends_at_text=str(item.ends_at),
        name=truncate(item.name, 120),
        attempts=str(item.attempts),
        version_text=str(item.version),
        feature_name_text=item.feature_name,
        summary_text=truncate(item.summary, 40),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_override_views(items: list[StorageTierOverride]) -> list[StorageTierOverrideView]:
    views: list[StorageTierOverrideView] = []
    for item in items:
        views.append(to_storage_tier_override_view(item))
    return views


def sum_storage_tier_override_view(view: StorageTierOverrideView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_attempts = int(view.attempts)
    parsed_version = int(view.version_text)
    return float(parsed_ends_at) + float(parsed_attempts) + float(parsed_version)


@dataclass
class StorageTierOverrideReport:
    """Totals of storage tier overrides by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_storage_tier_override_report(
    title: str,
    items: list[StorageTierOverride],
    clock: Clock,
) -> StorageTierOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_storage_tier_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_storage_tier_override(score: float) -> str:
    """Names the band a storage tier override score falls in."""
    if score < 13.1:
        return "ok"
    if score < 31.0:
        return "watch"
    if score < 79.5:
        return "elevated"
    return "medium"


def storage_tier_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def storage_tier_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45298.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45298.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_idle_cluster_adjustments_for_override(items: list[IdleClusterAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_storage_tier_overrides_from_adjustment(items: list[IdleClusterAdjustment]) -> list[StorageTierOverride]:
    out: list[StorageTierOverride] = []
    for item in items:
        derived = new_storage_tier_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_storage_tier_override(item: StorageTierOverride) -> float:
    return idle_cluster_adjustment_weight(5, True)
