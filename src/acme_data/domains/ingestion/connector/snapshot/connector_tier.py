"""Connector tiers: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorTierStatus(StrEnum):
    """Where a connector tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorTier:
    """A connector tier. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    owner_team: str
    freshness_hours: int
    status: ConnectorTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorTierStatus) -> bool:
        match self.status:
            case ConnectorTierStatus.NEW:
                return next_ == ConnectorTierStatus.FAILED
            case ConnectorTierStatus.QUEUED:
                return next_ == ConnectorTierStatus.RUNNING or next_ == ConnectorTierStatus.DONE
            case ConnectorTierStatus.RUNNING:
                return next_ == ConnectorTierStatus.DONE
            case ConnectorTierStatus.DONE:
                match next_:
                    case ConnectorTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.freshness_hours) - float(self.updated_at), 2)

    def copy(self) -> ConnectorTier:
        return ConnectorTier(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_connector_tier(code: str, name: str) -> ConnectorTier:
    """Starts a connector tier in status new."""
    return ConnectorTier(
        code=code,
        name=name,
        updated_at=0,
        owner_team="",
        freshness_hours=0,
        status=ConnectorTierStatus.NEW,
    )


class ConnectorTierRule(Protocol):
    """A rule a connector tier must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorTier) -> list[str]: ...


@dataclass
class ConnectorTierCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorTierFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorTier) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorTierRequiredNameRule:
    message: str

    def check(self, item: ConnectorTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorTierAllowedNameRule:
    allowed: list[str]

    def check(self, item: ConnectorTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class ConnectorTierCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorTierNameLengthRule:
    max_length: int

    def check(self, item: ConnectorTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorTierValidator:
    """Runs every rule of a connector tier."""

    rules: list[ConnectorTierRule]

    def validate(self, item: ConnectorTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_tier_validator() -> ConnectorTierValidator:
    return ConnectorTierValidator(
        rules=[ConnectorTierCodePrefixRule(prefix="OPS"), ConnectorTierFreshnessHoursRangeRule(min=16, max=16), ConnectorTierRequiredNameRule(message="connector tier needs an entry"), ConnectorTierAllowedNameRule(allowed=["fallback", "batched"]), ConnectorTierCodeLengthRule(max_length=1000), ConnectorTierNameLengthRule(max_length=3600)],
    )


class ConnectorTierStore(Protocol):
    """Keeps connector tiers by code."""

    def find(self, code: str) -> ConnectorTier | None: ...

    def save(self, item: ConnectorTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorTier]: ...


@dataclass
class MemoryConnectorTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorTier]
    order: list[str]

    def find(self, code: str) -> ConnectorTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorTier) -> None:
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

    def list(self) -> list[ConnectorTier]:
        out: list[ConnectorTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_tier_store() -> ConnectorTierStore:
    return MemoryConnectorTierStore(items={}, order=[])


@dataclass
class CachedConnectorTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorTierStore
    entries: dict[str, ConnectorTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorTier]:
        return self.inner.list()


def new_cached_connector_tier_store(inner: MemoryConnectorTierStore, ttl: int, clock: Clock) -> ConnectorTierStore:
    return CachedConnectorTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorTierQuery:
    """Selects connector tiers. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorTier) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorTier]) -> list[ConnectorTier]:
        matched: list[ConnectorTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_tiers(store: ConnectorTierStore, query: ConnectorTierQuery) -> list[ConnectorTier]:
    return query.apply(store.list())


@dataclass
class ConnectorTierView:
    """How screens and exports show a connector tier."""

    code_text: str
    name: str
    updated_at_text: str
    owner_team: str
    freshness_hours: str
    status_label: str


def to_connector_tier_view(item: ConnectorTier) -> ConnectorTierView:
    return ConnectorTierView(
        code_text=item.code,
        name=item.name,
        updated_at_text=str(item.updated_at),
        owner_team=item.owner_team,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_connector_tier_views(items: list[ConnectorTier]) -> list[ConnectorTierView]:
    views: list[ConnectorTierView] = []
    for item in items:
        views.append(to_connector_tier_view(item))
    return views


def sum_connector_tier_view(view: ConnectorTierView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_updated_at) + float(parsed_freshness_hours)


@dataclass
class ConnectorTierReport:
    """Totals of connector tiers by owner team."""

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


def build_connector_tier_report(title: str, items: list[ConnectorTier], clock: Clock) -> ConnectorTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorTierDesk:
    """Moves connector tiers through their life cycle and keeps a journal of what it did."""

    store: ConnectorTierStore
    validator: ConnectorTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_connector_tier_desk(store: ConnectorTierStore, clock: Clock) -> ConnectorTierDesk:
    return ConnectorTierDesk(store=store, validator=default_connector_tier_validator(), clock=clock, journal=[])


def connector_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_tier(score: float) -> str:
    """Names the band a connector tier score falls in."""
    if score < 24.1:
        return "medium"
    if score < 66.9:
        return "high"
    if score < 67.3:
        return "ok"
    if score < 69.6:
        return "low"
    return "minimal"
