"""Fallback query cost manifests: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.tier_review.capped_storage_tier_manifest import (
    CappedStorageTierManifest,
)
from acme_data.domains.costops.storage_tier.tier_review.seasonal_storage_tier_review import (
    seasonal_storage_tier_review_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackQueryCostManifestStatus(StrEnum):
    """Where a fallback query cost manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackQueryCostManifest:
    """A fallback query cost manifest. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    drift: float
    weight: float
    summary: str
    limit: int
    reviewer: str
    external_ref: str
    locale: str
    starts_at: int
    status: FallbackQueryCostManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryCostManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryCostManifestStatus) -> bool:
        match self.status:
            case FallbackQueryCostManifestStatus.CREATED:
                match next_:
                    case FallbackQueryCostManifestStatus.VALIDATED:
                        return True
                return False
            case FallbackQueryCostManifestStatus.VALIDATED:
                match next_:
                    case FallbackQueryCostManifestStatus.RETIRED:
                        return True
                return False
            case FallbackQueryCostManifestStatus.PUBLISHED:
                match next_:
                    case FallbackQueryCostManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryCostManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query cost manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(float(self.starts_at) + self.maximum, 2)

    def copy(self) -> FallbackQueryCostManifest:
        return FallbackQueryCostManifest(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            drift=self.drift,
            weight=self.weight,
            summary=self.summary,
            limit=self.limit,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            locale=self.locale,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_query_cost_manifest(code: str, title: str) -> FallbackQueryCostManifest:
    """Starts a fallback query cost manifest in status created."""
    return FallbackQueryCostManifest(
        code=code,
        title=title,
        maximum=0.0,
        drift=0.0,
        weight=0.0,
        summary="",
        limit=0,
        reviewer="",
        external_ref="",
        locale="",
        starts_at=0,
        status=FallbackQueryCostManifestStatus.CREATED,
    )


class FallbackQueryCostManifestRule(Protocol):
    """A rule a fallback query cost manifest must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryCostManifest) -> list[str]: ...


@dataclass
class FallbackQueryCostManifestDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackQueryCostManifest) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQueryCostManifestRequiredTitleRule:
    message: str

    def check(self, item: FallbackQueryCostManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostManifestSummaryLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostManifest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostManifestRequiredReviewerRule:
    message: str

    def check(self, item: FallbackQueryCostManifest) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostManifestCodePrefixRule:
    prefix: str

    def check(self, item: FallbackQueryCostManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackQueryCostManifestAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: FallbackQueryCostManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is below minimum"]
        return []


@dataclass
class FallbackQueryCostManifestValidator:
    """Runs every rule of a fallback query cost manifest."""

    rules: list[FallbackQueryCostManifestRule]

    def validate(self, item: FallbackQueryCostManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackQueryCostManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryCostManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_cost_manifest_validator() -> FallbackQueryCostManifestValidator:
    return FallbackQueryCostManifestValidator(
        rules=[FallbackQueryCostManifestDriftRangeRule(min=6.4, max=1616.6), FallbackQueryCostManifestRequiredTitleRule(message="fallback query cost manifest needs a value"), FallbackQueryCostManifestSummaryLengthRule(max_length=1000), FallbackQueryCostManifestRequiredReviewerRule(message="fallback query cost manifest needs a value"), FallbackQueryCostManifestCodePrefixRule(prefix="OPS"), FallbackQueryCostManifestAllowedLocaleRule(allowed=[])],
    )


class FallbackQueryCostManifestStore(Protocol):
    """Keeps fallback query cost manifests by code."""

    def find(self, code: str) -> FallbackQueryCostManifest | None: ...

    def save(self, item: FallbackQueryCostManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryCostManifest]: ...


@dataclass
class MemoryFallbackQueryCostManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryCostManifest]
    order: list[str]

    def find(self, code: str) -> FallbackQueryCostManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryCostManifest) -> None:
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

    def list(self) -> list[FallbackQueryCostManifest]:
        out: list[FallbackQueryCostManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_cost_manifest_store() -> FallbackQueryCostManifestStore:
    return MemoryFallbackQueryCostManifestStore(items={}, order=[])


@dataclass
class CachedFallbackQueryCostManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryCostManifestStore
    entries: dict[str, FallbackQueryCostManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryCostManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryCostManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryCostManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryCostManifest]:
        return self.inner.list()


def new_cached_fallback_query_cost_manifest_store(
    inner: MemoryFallbackQueryCostManifestStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryCostManifestStore:
    return CachedFallbackQueryCostManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryCostManifestQuery:
    """Selects fallback query cost manifests. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryCostManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryCostManifest]) -> list[FallbackQueryCostManifest]:
        matched: list[FallbackQueryCostManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_cost_manifests(
    store: FallbackQueryCostManifestStore,
    query: FallbackQueryCostManifestQuery,
) -> list[FallbackQueryCostManifest]:
    return query.apply(store.list())


@dataclass
class FallbackQueryCostManifestView:
    """How screens and exports show a fallback query cost manifest."""

    code: str
    title: str
    maximum_text: str
    drift: str
    weight: str
    summary: str
    limit: str
    reviewer_text: str
    external_ref: str
    locale: str
    starts_at: str
    status_label: str


def to_fallback_query_cost_manifest_view(item: FallbackQueryCostManifest) -> FallbackQueryCostManifestView:
    return FallbackQueryCostManifestView(
        code=item.code,
        title=truncate(item.title, 64),
        maximum_text=format(item.maximum, ".2f"),
        drift=format(item.drift, ".2f"),
        weight=format(item.weight, ".2f"),
        summary=item.summary,
        limit=str(item.limit),
        reviewer_text=item.reviewer,
        external_ref=item.external_ref,
        locale=truncate(item.locale, 80),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_query_cost_manifest_views(
    items: list[FallbackQueryCostManifest],
) -> list[FallbackQueryCostManifestView]:
    views: list[FallbackQueryCostManifestView] = []
    for item in items:
        views.append(to_fallback_query_cost_manifest_view(item))
    return views


def sum_fallback_query_cost_manifest_view(view: FallbackQueryCostManifestView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_drift = float(view.drift)
    parsed_weight = float(view.weight)
    return parsed_maximum + parsed_drift + parsed_weight


@dataclass
class FallbackQueryCostManifestReport:
    """Totals of fallback query cost manifests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_fallback_query_cost_manifest_report(
    title: str,
    items: list[FallbackQueryCostManifest],
    clock: Clock,
) -> FallbackQueryCostManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackQueryCostManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackQueryCostManifestDesk:
    """Moves fallback query cost manifests through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryCostManifestStore
    validator: FallbackQueryCostManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryCostManifestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryCostManifestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_query_cost_manifest_desk(
    store: FallbackQueryCostManifestStore,
    clock: Clock,
) -> FallbackQueryCostManifestDesk:
    return FallbackQueryCostManifestDesk(
        store=store,
        validator=default_fallback_query_cost_manifest_validator(),
        clock=clock,
        journal=[],
    )


def fallback_query_cost_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_query_cost_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71557.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71557.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_capped_storage_tier_manifests_for_manifest(
    items: list[CappedStorageTierManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_fallback_query_cost_manifests_from_manifest(
    items: list[CappedStorageTierManifest],
) -> list[FallbackQueryCostManifest]:
    out: list[FallbackQueryCostManifest] = []
    for item in items:
        derived = new_fallback_query_cost_manifest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_fallback_query_cost_manifest(item: FallbackQueryCostManifest) -> float:
    return seasonal_storage_tier_review_weight(1, True)
