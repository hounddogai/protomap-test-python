"""Default query cost targets: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class DefaultQueryCostTargetStatus(StrEnum):
    """Where a default query cost target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultQueryCostTarget:
    """A default query cost target as the query cost team keeps it."""

    code: str
    label: str
    name: str
    revision: int
    expires_at: int
    attempts: int
    active: bool
    partition: str
    pinned: bool
    freshness_hours: int
    status: DefaultQueryCostTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryCostTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryCostTargetStatus) -> bool:
        match self.status:
            case DefaultQueryCostTargetStatus.DRAFT:
                return next_ == DefaultQueryCostTargetStatus.SUSPENDED or next_ == DefaultQueryCostTargetStatus.CLOSED
            case DefaultQueryCostTargetStatus.PENDING:
                match next_:
                    case DefaultQueryCostTargetStatus.ACTIVE | DefaultQueryCostTargetStatus.SUSPENDED:
                        return True
                return False
            case DefaultQueryCostTargetStatus.ACTIVE:
                match next_:
                    case DefaultQueryCostTargetStatus.SUSPENDED | DefaultQueryCostTargetStatus.CLOSED:
                        return True
                return False
            case DefaultQueryCostTargetStatus.SUSPENDED:
                match next_:
                    case DefaultQueryCostTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultQueryCostTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query cost target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.revision) + float(self.expires_at), 2)

    def copy(self) -> DefaultQueryCostTarget:
        return DefaultQueryCostTarget(
            code=self.code,
            label=self.label,
            name=self.name,
            revision=self.revision,
            expires_at=self.expires_at,
            attempts=self.attempts,
            active=self.active,
            partition=self.partition,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_query_cost_target(code: str, label: str) -> DefaultQueryCostTarget:
    """Starts a default query cost target in status draft."""
    return DefaultQueryCostTarget(
        code=code,
        label=label,
        name="",
        revision=0,
        expires_at=0,
        attempts=0,
        active=False,
        partition="",
        pinned=False,
        freshness_hours=0,
        status=DefaultQueryCostTargetStatus.DRAFT,
    )


class DefaultQueryCostTargetRule(Protocol):
    """A rule a default query cost target must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryCostTarget) -> list[str]: ...


@dataclass
class DefaultQueryCostTargetAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultQueryCostTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class DefaultQueryCostTargetFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DefaultQueryCostTarget) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class DefaultQueryCostTargetActiveGuardRule:
    limit: int

    def check(self, item: DefaultQueryCostTarget) -> list[str]:
        if item.active and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while active"]
        return []


@dataclass
class DefaultQueryCostTargetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultQueryCostTarget) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class DefaultQueryCostTargetRequiredCodeRule:
    message: str

    def check(self, item: DefaultQueryCostTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryCostTargetRequiredPartitionRule:
    message: str

    def check(self, item: DefaultQueryCostTarget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryCostTargetValidator:
    """Runs every rule of a default query cost target."""

    rules: list[DefaultQueryCostTargetRule]

    def validate(self, item: DefaultQueryCostTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQueryCostTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryCostTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_cost_target_validator() -> DefaultQueryCostTargetValidator:
    return DefaultQueryCostTargetValidator(
        rules=[DefaultQueryCostTargetAllowedNameRule(allowed=[]), DefaultQueryCostTargetFreshnessHoursRangeRule(min=32, max=1000), DefaultQueryCostTargetActiveGuardRule(limit=3600), DefaultQueryCostTargetRevisionRangeRule(min=64, max=120), DefaultQueryCostTargetRequiredCodeRule(message="default query cost target needs this field"), DefaultQueryCostTargetRequiredPartitionRule(message="default query cost target needs this field")],
    )


class DefaultQueryCostTargetStore(Protocol):
    """Keeps default query cost targets by code."""

    def find(self, code: str) -> DefaultQueryCostTarget | None: ...

    def save(self, item: DefaultQueryCostTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQueryCostTarget]: ...


@dataclass
class MemoryDefaultQueryCostTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQueryCostTarget]
    order: list[str]

    def find(self, code: str) -> DefaultQueryCostTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQueryCostTarget) -> None:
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

    def list(self) -> list[DefaultQueryCostTarget]:
        out: list[DefaultQueryCostTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_query_cost_target_store() -> DefaultQueryCostTargetStore:
    return MemoryDefaultQueryCostTargetStore(items={}, order=[])


@dataclass
class CachedDefaultQueryCostTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQueryCostTargetStore
    entries: dict[str, DefaultQueryCostTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQueryCostTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQueryCostTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQueryCostTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQueryCostTarget]:
        return self.inner.list()


def new_cached_default_query_cost_target_store(
    inner: MemoryDefaultQueryCostTargetStore,
    ttl: int,
    clock: Clock,
) -> DefaultQueryCostTargetStore:
    return CachedDefaultQueryCostTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQueryCostTargetQuery:
    """Selects default query cost targets. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQueryCostTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQueryCostTarget]) -> list[DefaultQueryCostTarget]:
        matched: list[DefaultQueryCostTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_query_cost_targets(
    store: DefaultQueryCostTargetStore,
    query: DefaultQueryCostTargetQuery,
) -> list[DefaultQueryCostTarget]:
    return query.apply(store.list())


@dataclass
class DefaultQueryCostTargetView:
    """How screens and exports show a default query cost target."""

    code: str
    label_text: str
    name: str
    revision_text: str
    expires_at: str
    attempts_text: str
    active_text: str
    partition: str
    pinned: str
    freshness_hours_text: str
    status_label: str


def to_default_query_cost_target_view(item: DefaultQueryCostTarget) -> DefaultQueryCostTargetView:
    return DefaultQueryCostTargetView(
        code=item.code,
        label_text=item.label,
        name=item.name,
        revision_text=str(item.revision),
        expires_at=str(item.expires_at),
        attempts_text=str(item.attempts),
        active_text=f"{item.active}",
        partition=truncate(item.partition, 120),
        pinned=f"{item.pinned}",
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_default_query_cost_target_views(items: list[DefaultQueryCostTarget]) -> list[DefaultQueryCostTargetView]:
    views: list[DefaultQueryCostTargetView] = []
    for item in items:
        views.append(to_default_query_cost_target_view(item))
    return views


def sum_default_query_cost_target_view(view: DefaultQueryCostTargetView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_expires_at = int(view.expires_at)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_revision) + float(parsed_expires_at) + float(parsed_attempts)


@dataclass
class DefaultQueryCostTargetDesk:
    """Moves default query cost targets through their life cycle and keeps a journal of what it did."""

    store: DefaultQueryCostTargetStore
    validator: DefaultQueryCostTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost target {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQueryCostTargetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQueryCostTargetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_query_cost_target_desk(
    store: DefaultQueryCostTargetStore,
    clock: Clock,
) -> DefaultQueryCostTargetDesk:
    return DefaultQueryCostTargetDesk(
        store=store,
        validator=default_default_query_cost_target_validator(),
        clock=clock,
        journal=[],
    )


def default_query_cost_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_default_query_cost_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
