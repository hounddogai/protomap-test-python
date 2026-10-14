"""Dimension templates: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.tier.cache_entry_exception import (
    CacheEntryException,
    normalize_cache_entry_exception_code,
)
from acme_data.domains.semantic.query_plan.rule.query_plan_agreement import query_plan_agreement_weight
from acme_data.domains.semantic.query_plan.rule.query_plan_rule import QueryPlanRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionTemplateStatus(StrEnum):
    """Where a dimension template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DimensionTemplate:
    """One dimension template, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    threshold: float
    tags: list[str]
    window_days: int
    grace_days: int
    discount: float
    active: bool
    capacity: int
    status: DimensionTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DimensionTemplateStatus) -> bool:
        match self.status:
            case DimensionTemplateStatus.DRAFT:
                return next_ == DimensionTemplateStatus.PENDING or next_ == DimensionTemplateStatus.ACTIVE
            case DimensionTemplateStatus.PENDING:
                return next_ == DimensionTemplateStatus.SUSPENDED or next_ == DimensionTemplateStatus.CLOSED
            case DimensionTemplateStatus.ACTIVE:
                match next_:
                    case DimensionTemplateStatus.SUSPENDED | DimensionTemplateStatus.CLOSED:
                        return True
                return False
            case DimensionTemplateStatus.SUSPENDED:
                return next_ == DimensionTemplateStatus.CLOSED
        return False

    def move_to(self, next_: DimensionTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'dimension template'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) + self.discount, 2)

    def copy(self) -> DimensionTemplate:
        return DimensionTemplate(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            threshold=self.threshold,
            tags=self.tags,
            window_days=self.window_days,
            grace_days=self.grace_days,
            discount=self.discount,
            active=self.active,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_template(code: str, name: str) -> DimensionTemplate:
    """Starts a dimension template in status draft."""
    return DimensionTemplate(
        code=code,
        name=name,
        schema_version=0,
        threshold=0.0,
        tags=[],
        window_days=0,
        grace_days=0,
        discount=0.0,
        active=False,
        capacity=0,
        status=DimensionTemplateStatus.DRAFT,
    )


class DimensionTemplateStore(Protocol):
    """Keeps dimension templates by code."""

    def find(self, code: str) -> DimensionTemplate | None: ...

    def save(self, item: DimensionTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionTemplate]: ...


@dataclass
class MemoryDimensionTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionTemplate]
    order: list[str]

    def find(self, code: str) -> DimensionTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionTemplate) -> None:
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

    def list(self) -> list[DimensionTemplate]:
        out: list[DimensionTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_template_store() -> DimensionTemplateStore:
    return MemoryDimensionTemplateStore(items={}, order=[])


@dataclass
class CachedDimensionTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionTemplateStore
    entries: dict[str, DimensionTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionTemplate]:
        return self.inner.list()


def new_cached_dimension_template_store(
    inner: MemoryDimensionTemplateStore,
    ttl: int,
    clock: Clock,
) -> DimensionTemplateStore:
    return CachedDimensionTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionTemplateQuery:
    """Selects dimension templates. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionTemplate]) -> list[DimensionTemplate]:
        matched: list[DimensionTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_templates(
    store: DimensionTemplateStore,
    query: DimensionTemplateQuery,
) -> list[DimensionTemplate]:
    return query.apply(store.list())


@dataclass
class DimensionTemplateView:
    """How screens and exports show a dimension template."""

    code_text: str
    name: str
    schema_version: str
    threshold: str
    window_days_text: str
    grace_days: str
    discount: str
    active: str
    capacity_text: str
    status_label: str


def to_dimension_template_view(item: DimensionTemplate) -> DimensionTemplateView:
    return DimensionTemplateView(
        code_text=item.code,
        name=truncate(item.name, 80),
        schema_version=str(item.schema_version),
        threshold=format(item.threshold, ".2f"),
        window_days_text=str(item.window_days),
        grace_days=str(item.grace_days),
        discount=format(item.discount, ".2f"),
        active=f"{item.active}",
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_template_views(items: list[DimensionTemplate]) -> list[DimensionTemplateView]:
    views: list[DimensionTemplateView] = []
    for item in items:
        views.append(to_dimension_template_view(item))
    return views


def sum_dimension_template_view(view: DimensionTemplateView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_threshold = float(view.threshold)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_schema_version) + parsed_threshold + float(parsed_window_days)


@dataclass
class DimensionTemplateReport:
    """Totals of dimension templates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_dimension_template_report(
    title: str,
    items: list[DimensionTemplate],
    clock: Clock,
) -> DimensionTemplateReport:
    groups: dict[str, list[DimensionTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return DimensionTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26631.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26631.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_dimension_template_code(code: str) -> str:
    """Puts a dimension template code in its canonical DT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DT-"):
        return clean
    return f"DT-{clean.replace(' ', '-')}"


def dimension_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cache_entry_exceptions_for_template(items: list[CacheEntryException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_dimension_templates_from_exception(items: list[CacheEntryException]) -> list[DimensionTemplate]:
    out: list[DimensionTemplate] = []
    for item in items:
        derived = new_dimension_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_dimension_template(item: DimensionTemplate) -> str:
    return normalize_cache_entry_exception_code(item.code)


def summarize_query_plan_rules_for_template(items: list[QueryPlanRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_dimension_templates_from_rule(items: list[QueryPlanRule]) -> list[DimensionTemplate]:
    out: list[DimensionTemplate] = []
    for item in items:
        derived = new_dimension_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_dimension_template(item: DimensionTemplate) -> float:
    return query_plan_agreement_weight(9, True)
