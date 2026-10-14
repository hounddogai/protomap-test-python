"""Audit items: the record, its stores, calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.variance.weighted_audit_rollup import (
    WeightedAuditRollup,
    weighted_audit_rollup_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AuditItemStatus(StrEnum):
    """Where a audit item is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AuditItem:
    """A audit item as the audit team keeps it."""

    code: str
    name: str
    model_id: str
    null_ratio: float
    unit: str
    starts_at: int
    tags: list[str]
    cost: float
    status: AuditItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditItemStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AuditItemStatus) -> bool:
        match self.status:
            case AuditItemStatus.PLANNED:
                match next_:
                    case AuditItemStatus.COMPLETED | AuditItemStatus.CANCELLED:
                        return True
                return False
            case AuditItemStatus.SCHEDULED:
                match next_:
                    case AuditItemStatus.COMPLETED:
                        return True
                return False
            case AuditItemStatus.IN_PROGRESS:
                return next_ == AuditItemStatus.CANCELLED
            case AuditItemStatus.COMPLETED:
                match next_:
                    case AuditItemStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'audit item'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(self.null_ratio + float(self.starts_at), 2)

    def copy(self) -> AuditItem:
        return AuditItem(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            unit=self.unit,
            starts_at=self.starts_at,
            tags=self.tags,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_audit_item(code: str, name: str) -> AuditItem:
    """Starts a audit item in status planned."""
    return AuditItem(
        code=code,
        name=name,
        model_id="",
        null_ratio=0.0,
        unit="",
        starts_at=0,
        tags=[],
        cost=0.0,
        status=AuditItemStatus.PLANNED,
    )


class AuditItemStore(Protocol):
    """Keeps audit items by code."""

    def find(self, code: str) -> AuditItem | None: ...

    def save(self, item: AuditItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditItem]: ...


@dataclass
class MemoryAuditItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditItem]
    order: list[str]

    def find(self, code: str) -> AuditItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditItem) -> None:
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

    def list(self) -> list[AuditItem]:
        out: list[AuditItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_item_store() -> AuditItemStore:
    return MemoryAuditItemStore(items={}, order=[])


@dataclass
class CachedAuditItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditItemStore
    entries: dict[str, AuditItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditItem]:
        return self.inner.list()


def new_cached_audit_item_store(inner: MemoryAuditItemStore, ttl: int, clock: Clock) -> AuditItemStore:
    return CachedAuditItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditItemQuery:
    """Selects audit items. Empty fields match all."""

    unit: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditItem) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditItem]) -> list[AuditItem]:
        matched: list[AuditItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_items(store: AuditItemStore, query: AuditItemQuery) -> list[AuditItem]:
    return query.apply(store.list())


class AuditItemAdjuster(Protocol):
    """One step of the audit item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditItem, value: float) -> float: ...


@dataclass
class FlaggedAuditItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitAuditItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AuditItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAuditItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AuditItemNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: AuditItem, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class AuditItemEngine:
    """Runs the audit item steps in order and keeps a trace of each."""

    steps: list[AuditItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AuditItem) -> float:
        current = item.projected_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_audit_item_engine(flags: Registry) -> AuditItemEngine:
    return AuditItemEngine(
        steps=[FlaggedAuditItemAdjuster(flags=flags, flag="audit-item-manual", percent=2.2), UnitAuditItemAdjuster(factors={"south": 1.31, "retail": 1.21, "west": 1.13}), MinimumAuditItemAdjuster(minimum=12.3), AuditItemNullRatioOffsetAdjuster(weight=0.59)],
        trace=[],
        floor=1.1,
        ceiling=96213.2,
    )


@dataclass
class AuditItemView:
    """How screens and exports show a audit item."""

    code: str
    name: str
    model_id: str
    null_ratio: str
    unit_text: str
    starts_at: str
    cost: str
    status_label: str


def to_audit_item_view(item: AuditItem) -> AuditItemView:
    return AuditItemView(
        code=item.code,
        name=item.name,
        model_id=item.model_id,
        null_ratio=format(item.null_ratio, ".2f"),
        unit_text=item.unit,
        starts_at=str(item.starts_at),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_audit_item_views(items: list[AuditItem]) -> list[AuditItemView]:
    views: list[AuditItemView] = []
    for item in items:
        views.append(to_audit_item_view(item))
    return views


def sum_audit_item_view(view: AuditItemView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_starts_at = int(view.starts_at)
    parsed_cost = float(view.cost)
    return parsed_null_ratio + float(parsed_starts_at) + parsed_cost


def audit_item_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_audit_item_code(code: str) -> str:
    """Puts a audit item code in its canonical AI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AI-"):
        return clean
    return f"AI-{clean.replace(' ', '-')}"


def merge_audit_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_weighted_audit_rollups_for_item(items: list[WeightedAuditRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_audit_items_from_rollup(items: list[WeightedAuditRollup]) -> list[AuditItem]:
    out: list[AuditItem] = []
    for item in items:
        derived = new_audit_item(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_audit_item(item: AuditItem) -> str:
    return weighted_audit_rollup_bucket(item.projected_load())
