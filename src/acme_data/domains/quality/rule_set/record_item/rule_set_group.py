"""Rule set groups: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RuleSetGroupStatus(StrEnum):
    """Where a rule set group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RuleSetGroup:
    """A rule set group. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    expires_at: int
    active: bool
    segment: str
    region: str
    job_id: str
    quantity: int
    status: RuleSetGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetGroupStatus) -> bool:
        match self.status:
            case RuleSetGroupStatus.REQUESTED:
                match next_:
                    case RuleSetGroupStatus.EXPIRED:
                        return True
                return False
            case RuleSetGroupStatus.GRANTED:
                return next_ == RuleSetGroupStatus.REVOKED
            case RuleSetGroupStatus.REVOKED:
                match next_:
                    case RuleSetGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(float(self.quantity) * float(self.attempts), 2)

    def copy(self) -> RuleSetGroup:
        return RuleSetGroup(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            expires_at=self.expires_at,
            active=self.active,
            segment=self.segment,
            region=self.region,
            job_id=self.job_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rule_set_group(code: str, title: str) -> RuleSetGroup:
    """Starts a rule set group in status requested."""
    return RuleSetGroup(
        code=code,
        title=title,
        attempts=0,
        expires_at=0,
        active=False,
        segment="",
        region="",
        job_id="",
        quantity=0,
        status=RuleSetGroupStatus.REQUESTED,
    )


class RuleSetGroupStore(Protocol):
    """Keeps rule set groups by code."""

    def find(self, code: str) -> RuleSetGroup | None: ...

    def save(self, item: RuleSetGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetGroup]: ...


@dataclass
class MemoryRuleSetGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetGroup]
    order: list[str]

    def find(self, code: str) -> RuleSetGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetGroup) -> None:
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

    def list(self) -> list[RuleSetGroup]:
        out: list[RuleSetGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_group_store() -> RuleSetGroupStore:
    return MemoryRuleSetGroupStore(items={}, order=[])


@dataclass
class CachedRuleSetGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetGroupStore
    entries: dict[str, RuleSetGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetGroup]:
        return self.inner.list()


def new_cached_rule_set_group_store(inner: MemoryRuleSetGroupStore, ttl: int, clock: Clock) -> RuleSetGroupStore:
    return CachedRuleSetGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetGroupQuery:
    """Selects rule set groups. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetGroup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetGroup]) -> list[RuleSetGroup]:
        matched: list[RuleSetGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_groups(store: RuleSetGroupStore, query: RuleSetGroupQuery) -> list[RuleSetGroup]:
    return query.apply(store.list())


@dataclass
class RuleSetGroupView:
    """How screens and exports show a rule set group."""

    code: str
    title: str
    attempts: str
    expires_at_text: str
    active_text: str
    segment: str
    region: str
    job_id_text: str
    quantity_text: str
    status_label: str


def to_rule_set_group_view(item: RuleSetGroup) -> RuleSetGroupView:
    return RuleSetGroupView(
        code=item.code,
        title=truncate(item.title, 64),
        attempts=str(item.attempts),
        expires_at_text=str(item.expires_at),
        active_text=f"{item.active}",
        segment=truncate(item.segment, 40),
        region=item.region,
        job_id_text=truncate(item.job_id, 120),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_group_views(items: list[RuleSetGroup]) -> list[RuleSetGroupView]:
    views: list[RuleSetGroupView] = []
    for item in items:
        views.append(to_rule_set_group_view(item))
    return views


def sum_rule_set_group_view(view: RuleSetGroupView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_expires_at = int(view.expires_at_text)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_attempts) + float(parsed_expires_at) + float(parsed_quantity)


def probe_rule_set_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rule_set_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
