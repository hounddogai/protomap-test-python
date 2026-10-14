"""Join path mappings: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.audit.primary_dimension_audit import (
    PrimaryDimensionAudit,
    primary_dimension_audit_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class JoinPathMappingStatus(StrEnum):
    """Where a join path mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class JoinPathMapping:
    """The record of a join path mapping and its current status."""

    code: str
    label: str
    cost: float
    starts_at: int
    priority: int
    unit: str
    title: str
    status: JoinPathMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: JoinPathMappingStatus) -> bool:
        match self.status:
            case JoinPathMappingStatus.IDLE:
                match next_:
                    case JoinPathMappingStatus.DRAINING:
                        return True
                return False
            case JoinPathMappingStatus.WARMING:
                return next_ == JoinPathMappingStatus.STOPPED
            case JoinPathMappingStatus.READY:
                return next_ == JoinPathMappingStatus.DRAINING
            case JoinPathMappingStatus.DRAINING:
                match next_:
                    case JoinPathMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(self.cost * float(self.starts_at), 2)

    def copy(self) -> JoinPathMapping:
        return JoinPathMapping(
            code=self.code,
            label=self.label,
            cost=self.cost,
            starts_at=self.starts_at,
            priority=self.priority,
            unit=self.unit,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_join_path_mapping(code: str, label: str) -> JoinPathMapping:
    """Starts a join path mapping in status idle."""
    return JoinPathMapping(
        code=code,
        label=label,
        cost=0.0,
        starts_at=0,
        priority=0,
        unit="",
        title="",
        status=JoinPathMappingStatus.IDLE,
    )


class JoinPathMappingRule(Protocol):
    """A rule a join path mapping must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathMapping) -> list[str]: ...


@dataclass
class JoinPathMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathMapping) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class JoinPathMappingRequiredTitleRule:
    message: str

    def check(self, item: JoinPathMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathMappingRequiredLabelRule:
    message: str

    def check(self, item: JoinPathMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathMappingUnitLengthRule:
    max_length: int

    def check(self, item: JoinPathMapping) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathMappingTitleLengthRule:
    max_length: int

    def check(self, item: JoinPathMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathMappingLabelLengthRule:
    max_length: int

    def check(self, item: JoinPathMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathMappingValidator:
    """Runs every rule of a join path mapping."""

    rules: list[JoinPathMappingRule]

    def validate(self, item: JoinPathMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_mapping_validator() -> JoinPathMappingValidator:
    return JoinPathMappingValidator(
        rules=[JoinPathMappingPriorityRangeRule(min=16, max=80), JoinPathMappingRequiredTitleRule(message="join path mapping needs a value"), JoinPathMappingRequiredLabelRule(message="join path mapping needs this field"), JoinPathMappingUnitLengthRule(max_length=16), JoinPathMappingTitleLengthRule(max_length=80), JoinPathMappingLabelLengthRule(max_length=16)],
    )


class JoinPathMappingStore(Protocol):
    """Keeps join path mappings by code."""

    def find(self, code: str) -> JoinPathMapping | None: ...

    def save(self, item: JoinPathMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathMapping]: ...


@dataclass
class MemoryJoinPathMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathMapping]
    order: list[str]

    def find(self, code: str) -> JoinPathMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathMapping) -> None:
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

    def list(self) -> list[JoinPathMapping]:
        out: list[JoinPathMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_mapping_store() -> JoinPathMappingStore:
    return MemoryJoinPathMappingStore(items={}, order=[])


@dataclass
class CachedJoinPathMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathMappingStore
    entries: dict[str, JoinPathMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathMapping]:
        return self.inner.list()


def new_cached_join_path_mapping_store(
    inner: MemoryJoinPathMappingStore,
    ttl: int,
    clock: Clock,
) -> JoinPathMappingStore:
    return CachedJoinPathMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathMappingQuery:
    """Selects join path mappings. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathMapping]) -> list[JoinPathMapping]:
        matched: list[JoinPathMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_mappings(store: JoinPathMappingStore, query: JoinPathMappingQuery) -> list[JoinPathMapping]:
    return query.apply(store.list())


@dataclass
class JoinPathMappingView:
    """How screens and exports show a join path mapping."""

    code: str
    label: str
    cost: str
    starts_at_text: str
    priority: str
    unit_text: str
    title: str
    status_label: str


def to_join_path_mapping_view(item: JoinPathMapping) -> JoinPathMappingView:
    return JoinPathMappingView(
        code=item.code,
        label=item.label,
        cost=format(item.cost, ".2f"),
        starts_at_text=str(item.starts_at),
        priority=str(item.priority),
        unit_text=item.unit,
        title=truncate(item.title, 120),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_mapping_views(items: list[JoinPathMapping]) -> list[JoinPathMappingView]:
    views: list[JoinPathMappingView] = []
    for item in items:
        views.append(to_join_path_mapping_view(item))
    return views


def sum_join_path_mapping_view(view: JoinPathMappingView) -> float:
    parsed_cost = float(view.cost)
    parsed_starts_at = int(view.starts_at_text)
    parsed_priority = int(view.priority)
    return parsed_cost + float(parsed_starts_at) + float(parsed_priority)


@dataclass
class JoinPathMappingReport:
    """Totals of join path mappings by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_join_path_mapping_report(title: str, items: list[JoinPathMapping], clock: Clock) -> JoinPathMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_join_path_mapping(score: float) -> str:
    """Names the band a join path mapping score falls in."""
    if score < 15.6:
        return "elevated"
    if score < 57.8:
        return "ok"
    if score < 91.5:
        return "high"
    return "critical"


def normalize_join_path_mapping_code(code: str) -> str:
    """Puts a join path mapping code in its canonical JPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPM-"):
        return clean
    return f"JPM-{clean.replace(' ', '-')}"


def summarize_primary_dimension_audits_for_mapping(items: list[PrimaryDimensionAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_join_path_mappings_from_audit(items: list[PrimaryDimensionAudit]) -> list[JoinPathMapping]:
    out: list[JoinPathMapping] = []
    for item in items:
        derived = new_join_path_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_join_path_mapping(item: JoinPathMapping) -> float:
    return primary_dimension_audit_weight(7, True)
