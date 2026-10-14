"""Global analysis templates: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.seasonal_variant_record.lenient_variant_batch import (
    LenientVariantBatch,
)
from acme_data.domains.experimentation.variant.seasonal_variant_record.variant_adjustment import (
    normalize_variant_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalAnalysisTemplateStatus(StrEnum):
    """Where a global analysis template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalAnalysisTemplate:
    """A global analysis template as the analysis team keeps it."""

    code: str
    label: str
    owner_team: str
    rate: float
    retries: int
    limit: int
    updated_at: int
    accuracy: float
    cost: float
    status: GlobalAnalysisTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAnalysisTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalAnalysisTemplateStatus) -> bool:
        match self.status:
            case GlobalAnalysisTemplateStatus.CREATED:
                match next_:
                    case GlobalAnalysisTemplateStatus.VALIDATED | GlobalAnalysisTemplateStatus.RETIRED:
                        return True
                return False
            case GlobalAnalysisTemplateStatus.VALIDATED:
                match next_:
                    case GlobalAnalysisTemplateStatus.PUBLISHED | GlobalAnalysisTemplateStatus.RETIRED:
                        return True
                return False
            case GlobalAnalysisTemplateStatus.PUBLISHED:
                match next_:
                    case GlobalAnalysisTemplateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalAnalysisTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global analysis template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.limit) + float(self.updated_at), 2)

    def copy(self) -> GlobalAnalysisTemplate:
        return GlobalAnalysisTemplate(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            rate=self.rate,
            retries=self.retries,
            limit=self.limit,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_analysis_template(code: str, label: str) -> GlobalAnalysisTemplate:
    """Starts a global analysis template in status created."""
    return GlobalAnalysisTemplate(
        code=code,
        label=label,
        owner_team="",
        rate=0.0,
        retries=0,
        limit=0,
        updated_at=0,
        accuracy=0.0,
        cost=0.0,
        status=GlobalAnalysisTemplateStatus.CREATED,
    )


class GlobalAnalysisTemplateStore(Protocol):
    """Keeps global analysis templates by code."""

    def find(self, code: str) -> GlobalAnalysisTemplate | None: ...

    def save(self, item: GlobalAnalysisTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalAnalysisTemplate]: ...


@dataclass
class MemoryGlobalAnalysisTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalAnalysisTemplate]
    order: list[str]

    def find(self, code: str) -> GlobalAnalysisTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalAnalysisTemplate) -> None:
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

    def list(self) -> list[GlobalAnalysisTemplate]:
        out: list[GlobalAnalysisTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_analysis_template_store() -> GlobalAnalysisTemplateStore:
    return MemoryGlobalAnalysisTemplateStore(items={}, order=[])


@dataclass
class CachedGlobalAnalysisTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalAnalysisTemplateStore
    entries: dict[str, GlobalAnalysisTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalAnalysisTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalAnalysisTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalAnalysisTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalAnalysisTemplate]:
        return self.inner.list()


def new_cached_global_analysis_template_store(
    inner: MemoryGlobalAnalysisTemplateStore,
    ttl: int,
    clock: Clock,
) -> GlobalAnalysisTemplateStore:
    return CachedGlobalAnalysisTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalAnalysisTemplateQuery:
    """Selects global analysis templates. Empty fields match all."""

    owner_team: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalAnalysisTemplate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalAnalysisTemplate]) -> list[GlobalAnalysisTemplate]:
        matched: list[GlobalAnalysisTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_analysis_templates(
    store: GlobalAnalysisTemplateStore,
    query: GlobalAnalysisTemplateQuery,
) -> list[GlobalAnalysisTemplate]:
    return query.apply(store.list())


@dataclass
class GlobalAnalysisTemplateReport:
    """Totals of global analysis templates by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_global_analysis_template_report(
    title: str,
    items: list[GlobalAnalysisTemplate],
    clock: Clock,
) -> GlobalAnalysisTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalAnalysisTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_analysis_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def global_analysis_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9587.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9587.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_analysis_template_code(code: str) -> str:
    """Puts a global analysis template code in its canonical GAT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GAT-"):
        return clean
    return f"GAT-{clean.replace(' ', '-')}"


def global_analysis_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_lenient_variant_batches_for_template(items: list[LenientVariantBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_global_analysis_templates_from_batch(items: list[LenientVariantBatch]) -> list[GlobalAnalysisTemplate]:
    out: list[GlobalAnalysisTemplate] = []
    for item in items:
        derived = new_global_analysis_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_global_analysis_template(item: GlobalAnalysisTemplate) -> str:
    return normalize_variant_adjustment_code(item.code)
