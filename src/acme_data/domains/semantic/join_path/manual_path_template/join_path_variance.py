"""Join path variances: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class JoinPathVarianceStatus(StrEnum):
    """Where a join path variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class JoinPathVariance:
    """A join path variance. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    margin: float
    model_id: str
    contact_email: str
    drift: float
    phone: str
    status: JoinPathVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: JoinPathVarianceStatus) -> bool:
        match self.status:
            case JoinPathVarianceStatus.DRAFT:
                return next_ == JoinPathVarianceStatus.PENDING
            case JoinPathVarianceStatus.PENDING:
                return next_ == JoinPathVarianceStatus.CLOSED
            case JoinPathVarianceStatus.ACTIVE:
                return next_ == JoinPathVarianceStatus.SUSPENDED
            case JoinPathVarianceStatus.SUSPENDED:
                return next_ == JoinPathVarianceStatus.CLOSED
        return False

    def move_to(self, next_: JoinPathVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'join path variance'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.margin + self.drift, 2)

    def copy(self) -> JoinPathVariance:
        return JoinPathVariance(
            code=self.code,
            label=self.label,
            cost=self.cost,
            margin=self.margin,
            model_id=self.model_id,
            contact_email=self.contact_email,
            drift=self.drift,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_variance(code: str, label: str) -> JoinPathVariance:
    """Starts a join path variance in status draft."""
    return JoinPathVariance(
        code=code,
        label=label,
        cost=0.0,
        margin=0.0,
        model_id="",
        contact_email="",
        drift=0.0,
        phone="",
        status=JoinPathVarianceStatus.DRAFT,
    )


class JoinPathVarianceStore(Protocol):
    """Keeps join path variances by code."""

    def find(self, code: str) -> JoinPathVariance | None: ...

    def save(self, item: JoinPathVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathVariance]: ...


@dataclass
class MemoryJoinPathVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathVariance]
    order: list[str]

    def find(self, code: str) -> JoinPathVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathVariance) -> None:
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

    def list(self) -> list[JoinPathVariance]:
        out: list[JoinPathVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_variance_store() -> JoinPathVarianceStore:
    return MemoryJoinPathVarianceStore(items={}, order=[])


@dataclass
class CachedJoinPathVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathVarianceStore
    entries: dict[str, JoinPathVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathVariance]:
        return self.inner.list()


def new_cached_join_path_variance_store(
    inner: MemoryJoinPathVarianceStore,
    ttl: int,
    clock: Clock,
) -> JoinPathVarianceStore:
    return CachedJoinPathVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathVarianceQuery:
    """Selects join path variances. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathVariance]) -> list[JoinPathVariance]:
        matched: list[JoinPathVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_variances(store: JoinPathVarianceStore, query: JoinPathVarianceQuery) -> list[JoinPathVariance]:
    return query.apply(store.list())


@dataclass
class JoinPathVarianceView:
    """How screens and exports show a join path variance."""

    code: str
    label_text: str
    cost: str
    margin: str
    model_id: str
    contact_email_text: str
    drift_text: str
    phone: str
    status_label: str


def to_join_path_variance_view(item: JoinPathVariance) -> JoinPathVarianceView:
    return JoinPathVarianceView(
        code=item.code,
        label_text=item.label,
        cost=format(item.cost, ".2f"),
        margin=format(item.margin, ".2f"),
        model_id=truncate(item.model_id, 120),
        contact_email_text=truncate(item.contact_email, 80),
        drift_text=format(item.drift, ".2f"),
        phone=truncate(item.phone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_variance_views(items: list[JoinPathVariance]) -> list[JoinPathVarianceView]:
    views: list[JoinPathVarianceView] = []
    for item in items:
        views.append(to_join_path_variance_view(item))
    return views


def sum_join_path_variance_view(view: JoinPathVarianceView) -> float:
    parsed_cost = float(view.cost)
    parsed_margin = float(view.margin)
    parsed_drift = float(view.drift_text)
    return parsed_cost + parsed_margin + parsed_drift


def probe_join_path_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
