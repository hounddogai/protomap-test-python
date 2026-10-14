"""Query cost bundles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QueryCostBundleStatus(StrEnum):
    """Where a query cost bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryCostBundle:
    """The record of a query cost bundle and its current status."""

    code: str
    title: str
    ratio: float
    reviewer: str
    phone: str
    updated_at: int
    window_days: int
    owner_team: str
    version: int
    column: str
    status: QueryCostBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryCostBundleStatus) -> bool:
        match self.status:
            case QueryCostBundleStatus.IDLE:
                match next_:
                    case QueryCostBundleStatus.WARMING | QueryCostBundleStatus.STOPPED:
                        return True
                return False
            case QueryCostBundleStatus.WARMING:
                return next_ == QueryCostBundleStatus.READY or next_ == QueryCostBundleStatus.STOPPED
            case QueryCostBundleStatus.READY:
                return next_ == QueryCostBundleStatus.DRAINING or next_ == QueryCostBundleStatus.STOPPED
            case QueryCostBundleStatus.DRAINING:
                return next_ == QueryCostBundleStatus.STOPPED
        return False

    def move_to(self, next_: QueryCostBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) * self.ratio, 2)

    def copy(self) -> QueryCostBundle:
        return QueryCostBundle(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            reviewer=self.reviewer,
            phone=self.phone,
            updated_at=self.updated_at,
            window_days=self.window_days,
            owner_team=self.owner_team,
            version=self.version,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_query_cost_bundle(code: str, title: str) -> QueryCostBundle:
    """Starts a query cost bundle in status idle."""
    return QueryCostBundle(
        code=code,
        title=title,
        ratio=0.0,
        reviewer="",
        phone="",
        updated_at=0,
        window_days=0,
        owner_team="",
        version=0,
        column="",
        status=QueryCostBundleStatus.IDLE,
    )


class QueryCostBundleRule(Protocol):
    """A rule a query cost bundle must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostBundle) -> list[str]: ...


@dataclass
class QueryCostBundlePhoneLengthRule:
    max_length: int

    def check(self, item: QueryCostBundle) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryCostBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class QueryCostBundleRequiredCodeRule:
    message: str

    def check(self, item: QueryCostBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostBundleRequiredTitleRule:
    message: str

    def check(self, item: QueryCostBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostBundleCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostBundleValidator:
    """Runs every rule of a query cost bundle."""

    rules: list[QueryCostBundleRule]

    def validate(self, item: QueryCostBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_bundle_validator() -> QueryCostBundleValidator:
    return QueryCostBundleValidator(
        rules=[QueryCostBundlePhoneLengthRule(max_length=32), QueryCostBundleAllowedCodeRule(allowed=["pending", "global", "batched"]), QueryCostBundleRequiredCodeRule(message="query cost bundle needs this field"), QueryCostBundleRequiredTitleRule(message="query cost bundle needs an entry"), QueryCostBundleCodeLengthRule(max_length=120)],
    )


class QueryCostBundleStore(Protocol):
    """Keeps query cost bundles by code."""

    def find(self, code: str) -> QueryCostBundle | None: ...

    def save(self, item: QueryCostBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostBundle]: ...


@dataclass
class MemoryQueryCostBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostBundle]
    order: list[str]

    def find(self, code: str) -> QueryCostBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostBundle) -> None:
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

    def list(self) -> list[QueryCostBundle]:
        out: list[QueryCostBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_bundle_store() -> QueryCostBundleStore:
    return MemoryQueryCostBundleStore(items={}, order=[])


@dataclass
class CachedQueryCostBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostBundleStore
    entries: dict[str, QueryCostBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostBundle]:
        return self.inner.list()


def new_cached_query_cost_bundle_store(
    inner: MemoryQueryCostBundleStore,
    ttl: int,
    clock: Clock,
) -> QueryCostBundleStore:
    return CachedQueryCostBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostBundleQuery:
    """Selects query cost bundles. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostBundle]) -> list[QueryCostBundle]:
        matched: list[QueryCostBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_bundles(store: QueryCostBundleStore, query: QueryCostBundleQuery) -> list[QueryCostBundle]:
    return query.apply(store.list())


@dataclass
class QueryCostBundleView:
    """How screens and exports show a query cost bundle."""

    code_text: str
    title: str
    ratio: str
    reviewer: str
    phone: str
    updated_at: str
    window_days: str
    owner_team: str
    version_text: str
    column_text: str
    status_label: str


def to_query_cost_bundle_view(item: QueryCostBundle) -> QueryCostBundleView:
    return QueryCostBundleView(
        code_text=truncate(item.code, 40),
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        reviewer=item.reviewer,
        phone=truncate(item.phone, 120),
        updated_at=str(item.updated_at),
        window_days=str(item.window_days),
        owner_team=truncate(item.owner_team, 120),
        version_text=str(item.version),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_bundle_views(items: list[QueryCostBundle]) -> list[QueryCostBundleView]:
    views: list[QueryCostBundleView] = []
    for item in items:
        views.append(to_query_cost_bundle_view(item))
    return views


def sum_query_cost_bundle_view(view: QueryCostBundleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_updated_at = int(view.updated_at)
    parsed_window_days = int(view.window_days)
    return parsed_ratio + float(parsed_updated_at) + float(parsed_window_days)


@dataclass
class QueryCostBundleWorkflow:
    """Moves query cost bundles through their life cycle and keeps a journal of what it did."""

    store: QueryCostBundleStore
    validator: QueryCostBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostBundleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostBundleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_cost_bundle_workflow(store: QueryCostBundleStore, clock: Clock) -> QueryCostBundleWorkflow:
    return QueryCostBundleWorkflow(
        store=store,
        validator=default_query_cost_bundle_validator(),
        clock=clock,
        journal=[],
    )


def merge_query_cost_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_cost_bundle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def query_cost_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42030.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42030.0:
            break
        spent += amount
        accepted += 1
    return accepted
