"""Join path entries: the record, its validation rules, stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.window.query_plan_ledger import query_plan_ledger_bucket
from acme_data.domains.semantic.query_plan.window.query_plan_window import QueryPlanWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class JoinPathEntryStatus(StrEnum):
    """Where a join path entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class JoinPathEntry:
    """One join path entry, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    model_id: str
    ratio: float
    partition: str
    expires_at: int
    schema_version: int
    status: JoinPathEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: JoinPathEntryStatus) -> bool:
        match self.status:
            case JoinPathEntryStatus.IDLE:
                return next_ == JoinPathEntryStatus.STOPPED
            case JoinPathEntryStatus.WARMING:
                return next_ == JoinPathEntryStatus.STOPPED
            case JoinPathEntryStatus.READY:
                match next_:
                    case JoinPathEntryStatus.STOPPED:
                        return True
                return False
            case JoinPathEntryStatus.DRAINING:
                match next_:
                    case JoinPathEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(self.ratio - float(self.expires_at), 2)

    def copy(self) -> JoinPathEntry:
        return JoinPathEntry(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            model_id=self.model_id,
            ratio=self.ratio,
            partition=self.partition,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_join_path_entry(code: str, title: str) -> JoinPathEntry:
    """Starts a join path entry in status idle."""
    return JoinPathEntry(
        code=code,
        title=title,
        quantity=0,
        model_id="",
        ratio=0.0,
        partition="",
        expires_at=0,
        schema_version=0,
        status=JoinPathEntryStatus.IDLE,
    )


class JoinPathEntryRule(Protocol):
    """A rule a join path entry must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathEntry) -> list[str]: ...


@dataclass
class JoinPathEntryPartitionLengthRule:
    max_length: int

    def check(self, item: JoinPathEntry) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathEntryModelIdLengthRule:
    max_length: int

    def check(self, item: JoinPathEntry) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: JoinPathEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class JoinPathEntryRequiredTitleRule:
    message: str

    def check(self, item: JoinPathEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathEntryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathEntry) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class JoinPathEntryCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathEntryValidator:
    """Runs every rule of a join path entry."""

    rules: list[JoinPathEntryRule]

    def validate(self, item: JoinPathEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_entry_validator() -> JoinPathEntryValidator:
    return JoinPathEntryValidator(
        rules=[JoinPathEntryPartitionLengthRule(max_length=64), JoinPathEntryModelIdLengthRule(max_length=32), JoinPathEntryAllowedCodeRule(allowed=["regional"]), JoinPathEntryRequiredTitleRule(message="join path entry needs a value"), JoinPathEntryQuantityRangeRule(min=80, max=86400), JoinPathEntryCodePrefixRule(prefix="ACM")],
    )


class JoinPathEntryStore(Protocol):
    """Keeps join path entries by code."""

    def find(self, code: str) -> JoinPathEntry | None: ...

    def save(self, item: JoinPathEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathEntry]: ...


@dataclass
class MemoryJoinPathEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathEntry]
    order: list[str]

    def find(self, code: str) -> JoinPathEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathEntry) -> None:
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

    def list(self) -> list[JoinPathEntry]:
        out: list[JoinPathEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_entry_store() -> JoinPathEntryStore:
    return MemoryJoinPathEntryStore(items={}, order=[])


@dataclass
class CachedJoinPathEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathEntryStore
    entries: dict[str, JoinPathEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathEntry]:
        return self.inner.list()


def new_cached_join_path_entry_store(inner: MemoryJoinPathEntryStore, ttl: int, clock: Clock) -> JoinPathEntryStore:
    return CachedJoinPathEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathEntryQuery:
    """Selects join path entries. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathEntry]) -> list[JoinPathEntry]:
        matched: list[JoinPathEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_entries(store: JoinPathEntryStore, query: JoinPathEntryQuery) -> list[JoinPathEntry]:
    return query.apply(store.list())


def normalize_join_path_entry_code(code: str) -> str:
    """Puts a join path entry code in its canonical JPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPE-"):
        return clean
    return f"JPE-{clean.replace(' ', '-')}"


def join_path_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_query_plan_windows_for_entry(items: list[QueryPlanWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_join_path_entries_from_window(items: list[QueryPlanWindow]) -> list[JoinPathEntry]:
    out: list[JoinPathEntry] = []
    for item in items:
        derived = new_join_path_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_join_path_entry(item: JoinPathEntry) -> str:
    return query_plan_ledger_bucket(item.weighted_exposure())
