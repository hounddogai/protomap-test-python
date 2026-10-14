"""Incident mappings: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.checkpoint.rolling_rule_set_checkpoint import (
    rolling_rule_set_checkpoint_weight,
)
from acme_data.domains.quality.rule_set.checkpoint.rule_set_agreement import RuleSetAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentMappingStatus(StrEnum):
    """Where a incident mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IncidentMapping:
    """One incident mapping, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    label: str
    partition: str
    timezone: str
    revision: int
    rate: float
    status: IncidentMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IncidentMappingStatus) -> bool:
        match self.status:
            case IncidentMappingStatus.DRAFT:
                match next_:
                    case IncidentMappingStatus.CLOSED:
                        return True
                return False
            case IncidentMappingStatus.PENDING:
                match next_:
                    case IncidentMappingStatus.ACTIVE | IncidentMappingStatus.SUSPENDED:
                        return True
                return False
            case IncidentMappingStatus.ACTIVE:
                match next_:
                    case IncidentMappingStatus.SUSPENDED | IncidentMappingStatus.CLOSED:
                        return True
                return False
            case IncidentMappingStatus.SUSPENDED:
                return next_ == IncidentMappingStatus.CLOSED
        return False

    def move_to(self, next_: IncidentMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.rate - float(self.expires_at), 2)

    def copy(self) -> IncidentMapping:
        return IncidentMapping(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            label=self.label,
            partition=self.partition,
            timezone=self.timezone,
            revision=self.revision,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_incident_mapping(code: str, title: str) -> IncidentMapping:
    """Starts a incident mapping in status draft."""
    return IncidentMapping(
        code=code,
        title=title,
        expires_at=0,
        label="",
        partition="",
        timezone="",
        revision=0,
        rate=0.0,
        status=IncidentMappingStatus.DRAFT,
    )


class IncidentMappingStore(Protocol):
    """Keeps incident mappings by code."""

    def find(self, code: str) -> IncidentMapping | None: ...

    def save(self, item: IncidentMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentMapping]: ...


@dataclass
class MemoryIncidentMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentMapping]
    order: list[str]

    def find(self, code: str) -> IncidentMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentMapping) -> None:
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

    def list(self) -> list[IncidentMapping]:
        out: list[IncidentMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_mapping_store() -> IncidentMappingStore:
    return MemoryIncidentMappingStore(items={}, order=[])


@dataclass
class CachedIncidentMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentMappingStore
    entries: dict[str, IncidentMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentMapping]:
        return self.inner.list()


def new_cached_incident_mapping_store(
    inner: MemoryIncidentMappingStore,
    ttl: int,
    clock: Clock,
) -> IncidentMappingStore:
    return CachedIncidentMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentMappingQuery:
    """Selects incident mappings. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentMapping]) -> list[IncidentMapping]:
        matched: list[IncidentMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_mappings(store: IncidentMappingStore, query: IncidentMappingQuery) -> list[IncidentMapping]:
    return query.apply(store.list())


class IncidentMappingAdjuster(Protocol):
    """One step of the incident mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentMapping, value: float) -> float: ...


@dataclass
class CapIncidentMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class IncidentMappingExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: IncidentMapping, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumIncidentMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentMappingEngine:
    """Runs the incident mapping steps in order and keeps a trace of each."""

    steps: list[IncidentMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentMapping) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_mapping_engine() -> IncidentMappingEngine:
    return IncidentMappingEngine(
        steps=[CapIncidentMappingAdjuster(cap=8609.0), IncidentMappingExpiresAtOffsetAdjuster(weight=0.78), MinimumIncidentMappingAdjuster(minimum=35.7)],
        trace=[],
        floor=0.9,
        ceiling=26694.1,
    )


@dataclass
class IncidentMappingView:
    """How screens and exports show a incident mapping."""

    code: str
    title_text: str
    expires_at: str
    label_text: str
    partition: str
    timezone: str
    revision: str
    rate_text: str
    status_label: str


def to_incident_mapping_view(item: IncidentMapping) -> IncidentMappingView:
    return IncidentMappingView(
        code=item.code,
        title_text=item.title,
        expires_at=str(item.expires_at),
        label_text=truncate(item.label, 40),
        partition=item.partition,
        timezone=item.timezone,
        revision=str(item.revision),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_mapping_views(items: list[IncidentMapping]) -> list[IncidentMappingView]:
    views: list[IncidentMappingView] = []
    for item in items:
        views.append(to_incident_mapping_view(item))
    return views


def sum_incident_mapping_view(view: IncidentMappingView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_revision = int(view.revision)
    parsed_rate = float(view.rate_text)
    return float(parsed_expires_at) + float(parsed_revision) + parsed_rate


@dataclass
class IncidentMappingReport:
    """Totals of incident mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_incident_mapping_report(title: str, items: list[IncidentMapping], clock: Clock) -> IncidentMappingReport:
    groups: dict[str, list[IncidentMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return IncidentMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_incident_mapping(score: float) -> str:
    """Names the band a incident mapping score falls in."""
    if score < 25.3:
        return "critical"
    if score < 79.1:
        return "high"
    return "minimal"


def summarize_rule_set_agreements_for_mapping(items: list[RuleSetAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_incident_mappings_from_agreement(items: list[RuleSetAgreement]) -> list[IncidentMapping]:
    out: list[IncidentMapping] = []
    for item in items:
        derived = new_incident_mapping(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_incident_mapping(item: IncidentMapping) -> float:
    return rolling_rule_set_checkpoint_weight(5, True)
