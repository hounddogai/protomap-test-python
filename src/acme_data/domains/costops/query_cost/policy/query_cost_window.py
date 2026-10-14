"""Query cost windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostWindowStatus(StrEnum):
    """Where a query cost window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryCostWindow:
    """A query cost window. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    model_id: str
    tags: list[str]
    description: str
    ends_at: int
    window_days: int
    status: QueryCostWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryCostWindowStatus) -> bool:
        match self.status:
            case QueryCostWindowStatus.PLANNED:
                return next_ == QueryCostWindowStatus.CANCELLED
            case QueryCostWindowStatus.SCHEDULED:
                return next_ == QueryCostWindowStatus.IN_PROGRESS or next_ == QueryCostWindowStatus.CANCELLED
            case QueryCostWindowStatus.IN_PROGRESS:
                match next_:
                    case QueryCostWindowStatus.COMPLETED | QueryCostWindowStatus.CANCELLED:
                        return True
                return False
            case QueryCostWindowStatus.COMPLETED:
                match next_:
                    case QueryCostWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(float(self.version) * float(self.window_days), 2)

    def copy(self) -> QueryCostWindow:
        return QueryCostWindow(
            code=self.code,
            name=self.name,
            version=self.version,
            model_id=self.model_id,
            tags=self.tags,
            description=self.description,
            ends_at=self.ends_at,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_cost_window(code: str, name: str) -> QueryCostWindow:
    """Starts a query cost window in status planned."""
    return QueryCostWindow(
        code=code,
        name=name,
        version=0,
        model_id="",
        tags=[],
        description="",
        ends_at=0,
        window_days=0,
        status=QueryCostWindowStatus.PLANNED,
    )


class QueryCostWindowRule(Protocol):
    """A rule a query cost window must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostWindow) -> list[str]: ...


@dataclass
class QueryCostWindowNameLengthRule:
    max_length: int

    def check(self, item: QueryCostWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostWindowRequiredNameRule:
    message: str

    def check(self, item: QueryCostWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostWindowVersionRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostWindow) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostWindowCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: QueryCostWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class QueryCostWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: QueryCostWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class QueryCostWindowValidator:
    """Runs every rule of a query cost window."""

    rules: list[QueryCostWindowRule]

    def validate(self, item: QueryCostWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_window_validator() -> QueryCostWindowValidator:
    return QueryCostWindowValidator(
        rules=[QueryCostWindowNameLengthRule(max_length=1000), QueryCostWindowRequiredNameRule(message="query cost window needs a value"), QueryCostWindowVersionRangeRule(min=32, max=64), QueryCostWindowCodeLengthRule(max_length=255), QueryCostWindowAllowedNameRule(allowed=["default", "strict", "strict"]), QueryCostWindowTagsLimitRule(max_count=255, banned=["fallback", "tiered"])],
    )


class QueryCostWindowStore(Protocol):
    """Keeps query cost windows by code."""

    def find(self, code: str) -> QueryCostWindow | None: ...

    def save(self, item: QueryCostWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostWindow]: ...


@dataclass
class MemoryQueryCostWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostWindow]
    order: list[str]

    def find(self, code: str) -> QueryCostWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostWindow) -> None:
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

    def list(self) -> list[QueryCostWindow]:
        out: list[QueryCostWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_window_store() -> QueryCostWindowStore:
    return MemoryQueryCostWindowStore(items={}, order=[])


@dataclass
class CachedQueryCostWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostWindowStore
    entries: dict[str, QueryCostWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostWindow]:
        return self.inner.list()


def new_cached_query_cost_window_store(
    inner: MemoryQueryCostWindowStore,
    ttl: int,
    clock: Clock,
) -> QueryCostWindowStore:
    return CachedQueryCostWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostWindowQuery:
    """Selects query cost windows. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostWindow]) -> list[QueryCostWindow]:
        matched: list[QueryCostWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_windows(store: QueryCostWindowStore, query: QueryCostWindowQuery) -> list[QueryCostWindow]:
    return query.apply(store.list())


@dataclass
class QueryCostWindowView:
    """How screens and exports show a query cost window."""

    code: str
    name: str
    version: str
    model_id_text: str
    description: str
    ends_at: str
    window_days_text: str
    status_label: str


def to_query_cost_window_view(item: QueryCostWindow) -> QueryCostWindowView:
    return QueryCostWindowView(
        code=item.code,
        name=truncate(item.name, 64),
        version=str(item.version),
        model_id_text=item.model_id,
        description=truncate(item.description, 64),
        ends_at=str(item.ends_at),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_window_views(items: list[QueryCostWindow]) -> list[QueryCostWindowView]:
    views: list[QueryCostWindowView] = []
    for item in items:
        views.append(to_query_cost_window_view(item))
    return views


def sum_query_cost_window_view(view: QueryCostWindowView) -> float:
    parsed_version = int(view.version)
    parsed_ends_at = int(view.ends_at)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_version) + float(parsed_ends_at) + float(parsed_window_days)


@dataclass
class QueryCostWindowService:
    """Moves query cost windows through their life cycle and keeps a journal of what it did."""

    store: QueryCostWindowStore
    validator: QueryCostWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost window {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_query_cost_window_service(store: QueryCostWindowStore, clock: Clock) -> QueryCostWindowService:
    return QueryCostWindowService(
        store=store,
        validator=default_query_cost_window_validator(),
        clock=clock,
        journal=[],
    )


def probe_query_cost_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
