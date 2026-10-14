"""Manual connector rules: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualConnectorRuleStatus(StrEnum):
    """Where a manual connector rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualConnectorRule:
    """One manual connector rule, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    job_id: str
    tags: list[str]
    expires_at: int
    status: ManualConnectorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConnectorRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualConnectorRuleStatus) -> bool:
        match self.status:
            case ManualConnectorRuleStatus.REQUESTED:
                return next_ == ManualConnectorRuleStatus.EXPIRED
            case ManualConnectorRuleStatus.GRANTED:
                return next_ == ManualConnectorRuleStatus.REVOKED
            case ManualConnectorRuleStatus.REVOKED:
                match next_:
                    case ManualConnectorRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConnectorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual connector rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> ManualConnectorRule:
        return ManualConnectorRule(
            code=self.code,
            label=self.label,
            column=self.column,
            job_id=self.job_id,
            tags=self.tags,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_connector_rule(code: str, label: str) -> ManualConnectorRule:
    """Starts a manual connector rule in status requested."""
    return ManualConnectorRule(
        code=code,
        label=label,
        column="",
        job_id="",
        tags=[],
        expires_at=0,
        status=ManualConnectorRuleStatus.REQUESTED,
    )


class ManualConnectorRuleStore(Protocol):
    """Keeps manual connector rules by code."""

    def find(self, code: str) -> ManualConnectorRule | None: ...

    def save(self, item: ManualConnectorRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConnectorRule]: ...


@dataclass
class MemoryManualConnectorRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConnectorRule]
    order: list[str]

    def find(self, code: str) -> ManualConnectorRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConnectorRule) -> None:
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

    def list(self) -> list[ManualConnectorRule]:
        out: list[ManualConnectorRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_connector_rule_store() -> ManualConnectorRuleStore:
    return MemoryManualConnectorRuleStore(items={}, order=[])


@dataclass
class CachedManualConnectorRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConnectorRuleStore
    entries: dict[str, ManualConnectorRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConnectorRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConnectorRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConnectorRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConnectorRule]:
        return self.inner.list()


def new_cached_manual_connector_rule_store(
    inner: MemoryManualConnectorRuleStore,
    ttl: int,
    clock: Clock,
) -> ManualConnectorRuleStore:
    return CachedManualConnectorRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConnectorRuleQuery:
    """Selects manual connector rules. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConnectorRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConnectorRule]) -> list[ManualConnectorRule]:
        matched: list[ManualConnectorRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_connector_rules(
    store: ManualConnectorRuleStore,
    query: ManualConnectorRuleQuery,
) -> list[ManualConnectorRule]:
    return query.apply(store.list())


@dataclass
class ManualConnectorRuleView:
    """How screens and exports show a manual connector rule."""

    code_text: str
    label: str
    column_text: str
    job_id: str
    expires_at: str
    status_label: str


def to_manual_connector_rule_view(item: ManualConnectorRule) -> ManualConnectorRuleView:
    return ManualConnectorRuleView(
        code_text=truncate(item.code, 64),
        label=item.label,
        column_text=truncate(item.column, 80),
        job_id=item.job_id,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_connector_rule_views(items: list[ManualConnectorRule]) -> list[ManualConnectorRuleView]:
    views: list[ManualConnectorRuleView] = []
    for item in items:
        views.append(to_manual_connector_rule_view(item))
    return views


def sum_manual_connector_rule_view(view: ManualConnectorRuleView) -> float:
    parsed_expires_at = int(view.expires_at)
    return float(parsed_expires_at)


def manual_connector_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37955.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37955.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_connector_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-connector-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_connector_rule_code(code: str) -> str:
    """Puts a manual connector rule code in its canonical MCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCR-"):
        return clean
    return f"MCR-{clean.replace(' ', '-')}"
