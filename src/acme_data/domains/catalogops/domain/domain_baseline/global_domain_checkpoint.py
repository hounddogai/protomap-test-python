"""Global domain checkpoints: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalDomainCheckpointStatus(StrEnum):
    """Where a global domain checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalDomainCheckpoint:
    """The record of a global domain checkpoint and its current status."""

    code: str
    label: str
    freshness_hours: int
    minimum: float
    approved: bool
    dataset_id: str
    quantity: int
    duration_minutes: int
    locale: str
    status: GlobalDomainCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDomainCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalDomainCheckpointStatus) -> bool:
        match self.status:
            case GlobalDomainCheckpointStatus.REQUESTED:
                return next_ == GlobalDomainCheckpointStatus.GRANTED
            case GlobalDomainCheckpointStatus.GRANTED:
                match next_:
                    case GlobalDomainCheckpointStatus.REVOKED | GlobalDomainCheckpointStatus.EXPIRED:
                        return True
                return False
            case GlobalDomainCheckpointStatus.REVOKED:
                match next_:
                    case GlobalDomainCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDomainCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global domain checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) * self.minimum, 2)

    def copy(self) -> GlobalDomainCheckpoint:
        return GlobalDomainCheckpoint(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            minimum=self.minimum,
            approved=self.approved,
            dataset_id=self.dataset_id,
            quantity=self.quantity,
            duration_minutes=self.duration_minutes,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_domain_checkpoint(code: str, label: str) -> GlobalDomainCheckpoint:
    """Starts a global domain checkpoint in status requested."""
    return GlobalDomainCheckpoint(
        code=code,
        label=label,
        freshness_hours=0,
        minimum=0.0,
        approved=False,
        dataset_id="",
        quantity=0,
        duration_minutes=0,
        locale="",
        status=GlobalDomainCheckpointStatus.REQUESTED,
    )


class GlobalDomainCheckpointStore(Protocol):
    """Keeps global domain checkpoints by code."""

    def find(self, code: str) -> GlobalDomainCheckpoint | None: ...

    def save(self, item: GlobalDomainCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDomainCheckpoint]: ...


@dataclass
class MemoryGlobalDomainCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDomainCheckpoint]
    order: list[str]

    def find(self, code: str) -> GlobalDomainCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDomainCheckpoint) -> None:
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

    def list(self) -> list[GlobalDomainCheckpoint]:
        out: list[GlobalDomainCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_domain_checkpoint_store() -> GlobalDomainCheckpointStore:
    return MemoryGlobalDomainCheckpointStore(items={}, order=[])


@dataclass
class CachedGlobalDomainCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDomainCheckpointStore
    entries: dict[str, GlobalDomainCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDomainCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDomainCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDomainCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDomainCheckpoint]:
        return self.inner.list()


def new_cached_global_domain_checkpoint_store(
    inner: MemoryGlobalDomainCheckpointStore,
    ttl: int,
    clock: Clock,
) -> GlobalDomainCheckpointStore:
    return CachedGlobalDomainCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDomainCheckpointQuery:
    """Selects global domain checkpoints. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDomainCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDomainCheckpoint]) -> list[GlobalDomainCheckpoint]:
        matched: list[GlobalDomainCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_domain_checkpoints(
    store: GlobalDomainCheckpointStore,
    query: GlobalDomainCheckpointQuery,
) -> list[GlobalDomainCheckpoint]:
    return query.apply(store.list())


@dataclass
class GlobalDomainCheckpointView:
    """How screens and exports show a global domain checkpoint."""

    code: str
    label: str
    freshness_hours_text: str
    minimum_text: str
    approved: str
    dataset_id_text: str
    quantity: str
    duration_minutes_text: str
    locale_text: str
    status_label: str


def to_global_domain_checkpoint_view(item: GlobalDomainCheckpoint) -> GlobalDomainCheckpointView:
    return GlobalDomainCheckpointView(
        code=truncate(item.code, 120),
        label=item.label,
        freshness_hours_text=str(item.freshness_hours),
        minimum_text=format(item.minimum, ".2f"),
        approved=f"{item.approved}",
        dataset_id_text=item.dataset_id,
        quantity=str(item.quantity),
        duration_minutes_text=str(item.duration_minutes),
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_global_domain_checkpoint_views(items: list[GlobalDomainCheckpoint]) -> list[GlobalDomainCheckpointView]:
    views: list[GlobalDomainCheckpointView] = []
    for item in items:
        views.append(to_global_domain_checkpoint_view(item))
    return views


def sum_global_domain_checkpoint_view(view: GlobalDomainCheckpointView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_minimum = float(view.minimum_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_freshness_hours) + parsed_minimum + float(parsed_quantity)


def global_domain_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_global_domain_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-domain-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_domain_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78062.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78062.0:
            break
        spent += amount
        accepted += 1
    return accepted
