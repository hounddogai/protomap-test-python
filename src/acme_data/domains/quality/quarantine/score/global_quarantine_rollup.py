"""Global quarantine rollups: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class GlobalQuarantineRollupStatus(StrEnum):
    """Where a global quarantine rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalQuarantineRollup:
    """A global quarantine rollup as the quarantine team keeps it."""

    code: str
    label: str
    channel: str
    floor_value: float
    title: str
    category: str
    updated_at: int
    version: int
    description: str
    freshness_hours: int
    status: GlobalQuarantineRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQuarantineRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalQuarantineRollupStatus) -> bool:
        match self.status:
            case GlobalQuarantineRollupStatus.PLANNED:
                return next_ == GlobalQuarantineRollupStatus.SCHEDULED
            case GlobalQuarantineRollupStatus.SCHEDULED:
                return next_ == GlobalQuarantineRollupStatus.COMPLETED
            case GlobalQuarantineRollupStatus.IN_PROGRESS:
                return next_ == GlobalQuarantineRollupStatus.COMPLETED or next_ == GlobalQuarantineRollupStatus.CANCELLED
            case GlobalQuarantineRollupStatus.COMPLETED:
                match next_:
                    case GlobalQuarantineRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQuarantineRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global quarantine rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'global quarantine rollup'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.floor_value - float(self.updated_at), 2)

    def copy(self) -> GlobalQuarantineRollup:
        return GlobalQuarantineRollup(
            code=self.code,
            label=self.label,
            channel=self.channel,
            floor_value=self.floor_value,
            title=self.title,
            category=self.category,
            updated_at=self.updated_at,
            version=self.version,
            description=self.description,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_quarantine_rollup(code: str, label: str) -> GlobalQuarantineRollup:
    """Starts a global quarantine rollup in status planned."""
    return GlobalQuarantineRollup(
        code=code,
        label=label,
        channel="",
        floor_value=0.0,
        title="",
        category="",
        updated_at=0,
        version=0,
        description="",
        freshness_hours=0,
        status=GlobalQuarantineRollupStatus.PLANNED,
    )


class GlobalQuarantineRollupRule(Protocol):
    """A rule a global quarantine rollup must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQuarantineRollup) -> list[str]: ...


@dataclass
class GlobalQuarantineRollupRequiredLabelRule:
    message: str

    def check(self, item: GlobalQuarantineRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQuarantineRollupTitleLengthRule:
    max_length: int

    def check(self, item: GlobalQuarantineRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQuarantineRollupRequiredTitleRule:
    message: str

    def check(self, item: GlobalQuarantineRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQuarantineRollupValidator:
    """Runs every rule of a global quarantine rollup."""

    rules: list[GlobalQuarantineRollupRule]

    def validate(self, item: GlobalQuarantineRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalQuarantineRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQuarantineRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_quarantine_rollup_validator() -> GlobalQuarantineRollupValidator:
    return GlobalQuarantineRollupValidator(
        rules=[GlobalQuarantineRollupRequiredLabelRule(message="global quarantine rollup needs an entry"), GlobalQuarantineRollupTitleLengthRule(max_length=32), GlobalQuarantineRollupRequiredTitleRule(message="global quarantine rollup needs this field")],
    )


class GlobalQuarantineRollupStore(Protocol):
    """Keeps global quarantine rollups by code."""

    def find(self, code: str) -> GlobalQuarantineRollup | None: ...

    def save(self, item: GlobalQuarantineRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQuarantineRollup]: ...


@dataclass
class MemoryGlobalQuarantineRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQuarantineRollup]
    order: list[str]

    def find(self, code: str) -> GlobalQuarantineRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQuarantineRollup) -> None:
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

    def list(self) -> list[GlobalQuarantineRollup]:
        out: list[GlobalQuarantineRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_quarantine_rollup_store() -> GlobalQuarantineRollupStore:
    return MemoryGlobalQuarantineRollupStore(items={}, order=[])


@dataclass
class CachedGlobalQuarantineRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQuarantineRollupStore
    entries: dict[str, GlobalQuarantineRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQuarantineRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQuarantineRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQuarantineRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQuarantineRollup]:
        return self.inner.list()


def new_cached_global_quarantine_rollup_store(
    inner: MemoryGlobalQuarantineRollupStore,
    ttl: int,
    clock: Clock,
) -> GlobalQuarantineRollupStore:
    return CachedGlobalQuarantineRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQuarantineRollupQuery:
    """Selects global quarantine rollups. Empty fields match all."""

    channel: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQuarantineRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQuarantineRollup]) -> list[GlobalQuarantineRollup]:
        matched: list[GlobalQuarantineRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_quarantine_rollups(
    store: GlobalQuarantineRollupStore,
    query: GlobalQuarantineRollupQuery,
) -> list[GlobalQuarantineRollup]:
    return query.apply(store.list())


@dataclass
class GlobalQuarantineRollupView:
    """How screens and exports show a global quarantine rollup."""

    code: str
    label_text: str
    channel: str
    floor_value: str
    title: str
    category_text: str
    updated_at: str
    version_text: str
    description: str
    freshness_hours: str
    status_label: str


def to_global_quarantine_rollup_view(item: GlobalQuarantineRollup) -> GlobalQuarantineRollupView:
    return GlobalQuarantineRollupView(
        code=item.code,
        label_text=truncate(item.label, 120),
        channel=item.channel,
        floor_value=format(item.floor_value, ".2f"),
        title=truncate(item.title, 64),
        category_text=item.category,
        updated_at=str(item.updated_at),
        version_text=str(item.version),
        description=item.description,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_global_quarantine_rollup_views(items: list[GlobalQuarantineRollup]) -> list[GlobalQuarantineRollupView]:
    views: list[GlobalQuarantineRollupView] = []
    for item in items:
        views.append(to_global_quarantine_rollup_view(item))
    return views


def sum_global_quarantine_rollup_view(view: GlobalQuarantineRollupView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_updated_at = int(view.updated_at)
    parsed_version = int(view.version_text)
    return parsed_floor_value + float(parsed_updated_at) + float(parsed_version)


def global_quarantine_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3794.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3794.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_quarantine_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_global_quarantine_rollup_code(code: str) -> str:
    """Puts a global quarantine rollup code in its canonical GQR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GQR-"):
        return clean
    return f"GQR-{clean.replace(' ', '-')}"
