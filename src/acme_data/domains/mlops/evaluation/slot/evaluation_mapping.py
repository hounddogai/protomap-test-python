"""Evaluation mappings: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.rule.adaptive_shadow_quota import adaptive_shadow_quota_bucket
from acme_data.domains.mlops.shadow.rule.shadow_rule import ShadowRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationMappingStatus(StrEnum):
    """Where a evaluation mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class EvaluationMapping:
    """The record of a evaluation mapping and its current status."""

    code: str
    label: str
    region: str
    limit: int
    grace_days: int
    minimum: float
    starts_at: int
    status: EvaluationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: EvaluationMappingStatus) -> bool:
        match self.status:
            case EvaluationMappingStatus.PLANNED:
                return next_ == EvaluationMappingStatus.SCHEDULED
            case EvaluationMappingStatus.SCHEDULED:
                match next_:
                    case EvaluationMappingStatus.IN_PROGRESS | EvaluationMappingStatus.CANCELLED:
                        return True
                return False
            case EvaluationMappingStatus.IN_PROGRESS:
                return next_ == EvaluationMappingStatus.CANCELLED
            case EvaluationMappingStatus.COMPLETED:
                match next_:
                    case EvaluationMappingStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(self.minimum * float(self.grace_days), 2)

    def copy(self) -> EvaluationMapping:
        return EvaluationMapping(
            code=self.code,
            label=self.label,
            region=self.region,
            limit=self.limit,
            grace_days=self.grace_days,
            minimum=self.minimum,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_evaluation_mapping(code: str, label: str) -> EvaluationMapping:
    """Starts a evaluation mapping in status planned."""
    return EvaluationMapping(
        code=code,
        label=label,
        region="",
        limit=0,
        grace_days=0,
        minimum=0.0,
        starts_at=0,
        status=EvaluationMappingStatus.PLANNED,
    )


class EvaluationMappingStore(Protocol):
    """Keeps evaluation mappings by code."""

    def find(self, code: str) -> EvaluationMapping | None: ...

    def save(self, item: EvaluationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationMapping]: ...


@dataclass
class MemoryEvaluationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationMapping]
    order: list[str]

    def find(self, code: str) -> EvaluationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationMapping) -> None:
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

    def list(self) -> list[EvaluationMapping]:
        out: list[EvaluationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_mapping_store() -> EvaluationMappingStore:
    return MemoryEvaluationMappingStore(items={}, order=[])


@dataclass
class CachedEvaluationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationMappingStore
    entries: dict[str, EvaluationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationMapping]:
        return self.inner.list()


def new_cached_evaluation_mapping_store(
    inner: MemoryEvaluationMappingStore,
    ttl: int,
    clock: Clock,
) -> EvaluationMappingStore:
    return CachedEvaluationMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationMappingQuery:
    """Selects evaluation mappings. Empty fields match all."""

    region: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationMapping) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationMapping]) -> list[EvaluationMapping]:
        matched: list[EvaluationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_mappings(
    store: EvaluationMappingStore,
    query: EvaluationMappingQuery,
) -> list[EvaluationMapping]:
    return query.apply(store.list())


@dataclass
class EvaluationMappingView:
    """How screens and exports show a evaluation mapping."""

    code: str
    label: str
    region: str
    limit_text: str
    grace_days_text: str
    minimum_text: str
    starts_at_text: str
    status_label: str


def to_evaluation_mapping_view(item: EvaluationMapping) -> EvaluationMappingView:
    return EvaluationMappingView(
        code=item.code,
        label=item.label,
        region=item.region,
        limit_text=str(item.limit),
        grace_days_text=str(item.grace_days),
        minimum_text=format(item.minimum, ".2f"),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_mapping_views(items: list[EvaluationMapping]) -> list[EvaluationMappingView]:
    views: list[EvaluationMappingView] = []
    for item in items:
        views.append(to_evaluation_mapping_view(item))
    return views


def sum_evaluation_mapping_view(view: EvaluationMappingView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_grace_days = int(view.grace_days_text)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_limit) + float(parsed_grace_days) + parsed_minimum


@dataclass
class EvaluationMappingReport:
    """Totals of evaluation mappings by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_evaluation_mapping_report(
    title: str,
    items: list[EvaluationMapping],
    clock: Clock,
) -> EvaluationMappingReport:
    groups: dict[str, list[EvaluationMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[EvaluationMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return EvaluationMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_evaluation_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def evaluation_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72822.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72822.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_evaluation_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_shadow_rules_for_mapping(items: list[ShadowRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_evaluation_mappings_from_rule(items: list[ShadowRule]) -> list[EvaluationMapping]:
    out: list[EvaluationMapping] = []
    for item in items:
        derived = new_evaluation_mapping(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_evaluation_mapping(item: EvaluationMapping) -> str:
    return adaptive_shadow_quota_bucket(item.effective_total())
