"""Shadow checkpoints: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowCheckpointStatus(StrEnum):
    """Where a shadow checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ShadowCheckpoint:
    """The record of a shadow checkpoint and its current status."""

    code: str
    title: str
    row_count: int
    drift: float
    partition: str
    grace_days: int
    timezone: str
    active: bool
    locale: str
    feature_name: str
    status: ShadowCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ShadowCheckpointStatus) -> bool:
        match self.status:
            case ShadowCheckpointStatus.IDLE:
                match next_:
                    case ShadowCheckpointStatus.READY:
                        return True
                return False
            case ShadowCheckpointStatus.WARMING:
                return next_ == ShadowCheckpointStatus.DRAINING or next_ == ShadowCheckpointStatus.STOPPED
            case ShadowCheckpointStatus.READY:
                match next_:
                    case ShadowCheckpointStatus.DRAINING | ShadowCheckpointStatus.STOPPED:
                        return True
                return False
            case ShadowCheckpointStatus.DRAINING:
                match next_:
                    case ShadowCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.grace_days) * float(self.row_count), 2)

    def copy(self) -> ShadowCheckpoint:
        return ShadowCheckpoint(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            drift=self.drift,
            partition=self.partition,
            grace_days=self.grace_days,
            timezone=self.timezone,
            active=self.active,
            locale=self.locale,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_shadow_checkpoint(code: str, title: str) -> ShadowCheckpoint:
    """Starts a shadow checkpoint in status idle."""
    return ShadowCheckpoint(
        code=code,
        title=title,
        row_count=0,
        drift=0.0,
        partition="",
        grace_days=0,
        timezone="",
        active=False,
        locale="",
        feature_name="",
        status=ShadowCheckpointStatus.IDLE,
    )


class ShadowCheckpointStore(Protocol):
    """Keeps shadow checkpoints by code."""

    def find(self, code: str) -> ShadowCheckpoint | None: ...

    def save(self, item: ShadowCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowCheckpoint]: ...


@dataclass
class MemoryShadowCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowCheckpoint]
    order: list[str]

    def find(self, code: str) -> ShadowCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowCheckpoint) -> None:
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

    def list(self) -> list[ShadowCheckpoint]:
        out: list[ShadowCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_checkpoint_store() -> ShadowCheckpointStore:
    return MemoryShadowCheckpointStore(items={}, order=[])


@dataclass
class CachedShadowCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowCheckpointStore
    entries: dict[str, ShadowCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowCheckpoint]:
        return self.inner.list()


def new_cached_shadow_checkpoint_store(
    inner: MemoryShadowCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ShadowCheckpointStore:
    return CachedShadowCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowCheckpointQuery:
    """Selects shadow checkpoints. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowCheckpoint]) -> list[ShadowCheckpoint]:
        matched: list[ShadowCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_checkpoints(store: ShadowCheckpointStore, query: ShadowCheckpointQuery) -> list[ShadowCheckpoint]:
    return query.apply(store.list())


@dataclass
class ShadowCheckpointView:
    """How screens and exports show a shadow checkpoint."""

    code: str
    title_text: str
    row_count: str
    drift: str
    partition: str
    grace_days: str
    timezone: str
    active: str
    locale: str
    feature_name: str
    status_label: str


def to_shadow_checkpoint_view(item: ShadowCheckpoint) -> ShadowCheckpointView:
    return ShadowCheckpointView(
        code=item.code,
        title_text=truncate(item.title, 40),
        row_count=str(item.row_count),
        drift=format(item.drift, ".2f"),
        partition=item.partition,
        grace_days=str(item.grace_days),
        timezone=item.timezone,
        active=f"{item.active}",
        locale=truncate(item.locale, 64),
        feature_name=truncate(item.feature_name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_checkpoint_views(items: list[ShadowCheckpoint]) -> list[ShadowCheckpointView]:
    views: list[ShadowCheckpointView] = []
    for item in items:
        views.append(to_shadow_checkpoint_view(item))
    return views


def sum_shadow_checkpoint_view(view: ShadowCheckpointView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_drift = float(view.drift)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_row_count) + parsed_drift + float(parsed_grace_days)


def shadow_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61188.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61188.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_shadow_checkpoint_code(code: str) -> str:
    """Puts a shadow checkpoint code in its canonical SC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SC-"):
        return clean
    return f"SC-{clean.replace(' ', '-')}"


def probe_shadow_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
