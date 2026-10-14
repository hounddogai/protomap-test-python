"""Rule set adjustments: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RuleSetAdjustmentStatus(StrEnum):
    """Where a rule set adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RuleSetAdjustment:
    """One rule set adjustment, with what the planners need to act on it."""

    code: str
    title: str
    contact_email: str
    starts_at: int
    row_count: int
    created_at: int
    priority: int
    status: RuleSetAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetAdjustmentStatus) -> bool:
        match self.status:
            case RuleSetAdjustmentStatus.CREATED:
                match next_:
                    case RuleSetAdjustmentStatus.VALIDATED:
                        return True
                return False
            case RuleSetAdjustmentStatus.VALIDATED:
                match next_:
                    case RuleSetAdjustmentStatus.PUBLISHED:
                        return True
                return False
            case RuleSetAdjustmentStatus.PUBLISHED:
                return next_ == RuleSetAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: RuleSetAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.starts_at) - float(self.priority), 2)

    def copy(self) -> RuleSetAdjustment:
        return RuleSetAdjustment(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            row_count=self.row_count,
            created_at=self.created_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rule_set_adjustment(code: str, title: str) -> RuleSetAdjustment:
    """Starts a rule set adjustment in status created."""
    return RuleSetAdjustment(
        code=code,
        title=title,
        contact_email="",
        starts_at=0,
        row_count=0,
        created_at=0,
        priority=0,
        status=RuleSetAdjustmentStatus.CREATED,
    )


class RuleSetAdjustmentStore(Protocol):
    """Keeps rule set adjustments by code."""

    def find(self, code: str) -> RuleSetAdjustment | None: ...

    def save(self, item: RuleSetAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetAdjustment]: ...


@dataclass
class MemoryRuleSetAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetAdjustment]
    order: list[str]

    def find(self, code: str) -> RuleSetAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetAdjustment) -> None:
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

    def list(self) -> list[RuleSetAdjustment]:
        out: list[RuleSetAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_adjustment_store() -> RuleSetAdjustmentStore:
    return MemoryRuleSetAdjustmentStore(items={}, order=[])


@dataclass
class CachedRuleSetAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetAdjustmentStore
    entries: dict[str, RuleSetAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetAdjustment]:
        return self.inner.list()


def new_cached_rule_set_adjustment_store(
    inner: MemoryRuleSetAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RuleSetAdjustmentStore:
    return CachedRuleSetAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetAdjustmentQuery:
    """Selects rule set adjustments. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetAdjustment]) -> list[RuleSetAdjustment]:
        matched: list[RuleSetAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_adjustments(
    store: RuleSetAdjustmentStore,
    query: RuleSetAdjustmentQuery,
) -> list[RuleSetAdjustment]:
    return query.apply(store.list())


@dataclass
class RuleSetAdjustmentView:
    """How screens and exports show a rule set adjustment."""

    code: str
    title: str
    contact_email: str
    starts_at_text: str
    row_count: str
    created_at_text: str
    priority: str
    status_label: str


def to_rule_set_adjustment_view(item: RuleSetAdjustment) -> RuleSetAdjustmentView:
    return RuleSetAdjustmentView(
        code=item.code,
        title=truncate(item.title, 120),
        contact_email=item.contact_email,
        starts_at_text=str(item.starts_at),
        row_count=str(item.row_count),
        created_at_text=str(item.created_at),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_adjustment_views(items: list[RuleSetAdjustment]) -> list[RuleSetAdjustmentView]:
    views: list[RuleSetAdjustmentView] = []
    for item in items:
        views.append(to_rule_set_adjustment_view(item))
    return views


def sum_rule_set_adjustment_view(view: RuleSetAdjustmentView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_row_count = int(view.row_count)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_starts_at) + float(parsed_row_count) + float(parsed_created_at)


def merge_rule_set_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rule_set_adjustment_code(code: str) -> str:
    """Puts a rule set adjustment code in its canonical RSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSA-"):
        return clean
    return f"RSA-{clean.replace(' ', '-')}"


def rule_set_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
