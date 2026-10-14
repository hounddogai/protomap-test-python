"""Cache entry metrics: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.segment.view_milestone import ViewMilestone
from acme_data.domains.semantic.view.segment.view_window import view_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryMetricStatus(StrEnum):
    """Where a cache entry metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryMetric:
    """One cache entry metric, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    ends_at: int
    country: str
    limit: int
    category: str
    job_id: str
    amount: float
    quantity: int
    status: CacheEntryMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryMetricStatus) -> bool:
        match self.status:
            case CacheEntryMetricStatus.CREATED:
                match next_:
                    case CacheEntryMetricStatus.VALIDATED | CacheEntryMetricStatus.PUBLISHED:
                        return True
                return False
            case CacheEntryMetricStatus.VALIDATED:
                return next_ == CacheEntryMetricStatus.PUBLISHED or next_ == CacheEntryMetricStatus.RETIRED
            case CacheEntryMetricStatus.PUBLISHED:
                return next_ == CacheEntryMetricStatus.RETIRED
        return False

    def move_to(self, next_: CacheEntryMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.limit) * self.amount, 2)

    def copy(self) -> CacheEntryMetric:
        return CacheEntryMetric(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            ends_at=self.ends_at,
            country=self.country,
            limit=self.limit,
            category=self.category,
            job_id=self.job_id,
            amount=self.amount,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cache_entry_metric(code: str, name: str) -> CacheEntryMetric:
    """Starts a cache entry metric in status created."""
    return CacheEntryMetric(
        code=code,
        name=name,
        freshness_hours=0,
        ends_at=0,
        country="",
        limit=0,
        category="",
        job_id="",
        amount=0.0,
        quantity=0,
        status=CacheEntryMetricStatus.CREATED,
    )


class CacheEntryMetricRule(Protocol):
    """A rule a cache entry metric must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryMetric) -> list[str]: ...


@dataclass
class CacheEntryMetricRequiredCategoryRule:
    message: str

    def check(self, item: CacheEntryMetric) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryMetricCategoryLengthRule:
    max_length: int

    def check(self, item: CacheEntryMetric) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryMetricFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryMetric) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryMetricValidator:
    """Runs every rule of a cache entry metric."""

    rules: list[CacheEntryMetricRule]

    def validate(self, item: CacheEntryMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_metric_validator() -> CacheEntryMetricValidator:
    return CacheEntryMetricValidator(
        rules=[CacheEntryMetricRequiredCategoryRule(message="cache entry metric needs a value"), CacheEntryMetricCategoryLengthRule(max_length=3600), CacheEntryMetricFreshnessHoursRangeRule(min=255, max=86400)],
    )


class CacheEntryMetricStore(Protocol):
    """Keeps cache entry metrics by code."""

    def find(self, code: str) -> CacheEntryMetric | None: ...

    def save(self, item: CacheEntryMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryMetric]: ...


@dataclass
class MemoryCacheEntryMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryMetric]
    order: list[str]

    def find(self, code: str) -> CacheEntryMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryMetric) -> None:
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

    def list(self) -> list[CacheEntryMetric]:
        out: list[CacheEntryMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_metric_store() -> CacheEntryMetricStore:
    return MemoryCacheEntryMetricStore(items={}, order=[])


@dataclass
class CachedCacheEntryMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryMetricStore
    entries: dict[str, CacheEntryMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryMetric]:
        return self.inner.list()


def new_cached_cache_entry_metric_store(
    inner: MemoryCacheEntryMetricStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryMetricStore:
    return CachedCacheEntryMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryMetricQuery:
    """Selects cache entry metrics. Empty fields match all."""

    country: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryMetric]) -> list[CacheEntryMetric]:
        matched: list[CacheEntryMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_metrics(store: CacheEntryMetricStore, query: CacheEntryMetricQuery) -> list[CacheEntryMetric]:
    return query.apply(store.list())


@dataclass
class CacheEntryMetricView:
    """How screens and exports show a cache entry metric."""

    code: str
    name: str
    freshness_hours_text: str
    ends_at: str
    country_text: str
    limit: str
    category_text: str
    job_id: str
    amount: str
    quantity: str
    status_label: str


def to_cache_entry_metric_view(item: CacheEntryMetric) -> CacheEntryMetricView:
    return CacheEntryMetricView(
        code=item.code,
        name=item.name,
        freshness_hours_text=str(item.freshness_hours),
        ends_at=str(item.ends_at),
        country_text=truncate(item.country, 40),
        limit=str(item.limit),
        category_text=truncate(item.category, 64),
        job_id=item.job_id,
        amount=format(item.amount, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_metric_views(items: list[CacheEntryMetric]) -> list[CacheEntryMetricView]:
    views: list[CacheEntryMetricView] = []
    for item in items:
        views.append(to_cache_entry_metric_view(item))
    return views


def sum_cache_entry_metric_view(view: CacheEntryMetricView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_ends_at = int(view.ends_at)
    parsed_limit = int(view.limit)
    return float(parsed_freshness_hours) + float(parsed_ends_at) + float(parsed_limit)


@dataclass
class CacheEntryMetricReport:
    """Totals of cache entry metrics by country."""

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


def build_cache_entry_metric_report(
    title: str,
    items: list[CacheEntryMetric],
    clock: Clock,
) -> CacheEntryMetricReport:
    groups: dict[str, list[CacheEntryMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return CacheEntryMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryMetricWorkflow:
    """Moves cache entry metrics through their life cycle and keeps a journal of what it did."""

    store: CacheEntryMetricStore
    validator: CacheEntryMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryMetricStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cache_entry_metric_workflow(store: CacheEntryMetricStore, clock: Clock) -> CacheEntryMetricWorkflow:
    return CacheEntryMetricWorkflow(
        store=store,
        validator=default_cache_entry_metric_validator(),
        clock=clock,
        journal=[],
    )


def cache_entry_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69971.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69971.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cache_entry_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_view_milestones_for_metric(items: list[ViewMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_cache_entry_metrics_from_milestone(items: list[ViewMilestone]) -> list[CacheEntryMetric]:
    out: list[CacheEntryMetric] = []
    for item in items:
        derived = new_cache_entry_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_cache_entry_metric(item: CacheEntryMetric) -> str:
    return view_window_bucket(item.net_load())
