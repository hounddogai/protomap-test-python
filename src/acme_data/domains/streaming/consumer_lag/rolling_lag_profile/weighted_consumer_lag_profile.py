"""Weighted consumer lag profiles: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class WeightedConsumerLagProfileStatus(StrEnum):
    """Where a weighted consumer lag profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedConsumerLagProfile:
    """The record of a weighted consumer lag profile and its current status."""

    code: str
    name: str
    model_id: str
    grace_days: int
    margin: float
    score: float
    discount: float
    sequence: int
    status: WeightedConsumerLagProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsumerLagProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsumerLagProfileStatus) -> bool:
        match self.status:
            case WeightedConsumerLagProfileStatus.REQUESTED:
                return next_ == WeightedConsumerLagProfileStatus.GRANTED
            case WeightedConsumerLagProfileStatus.GRANTED:
                return next_ == WeightedConsumerLagProfileStatus.REVOKED
            case WeightedConsumerLagProfileStatus.REVOKED:
                return next_ == WeightedConsumerLagProfileStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedConsumerLagProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consumer lag profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.sequence) + self.discount, 2)

    def copy(self) -> WeightedConsumerLagProfile:
        return WeightedConsumerLagProfile(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            grace_days=self.grace_days,
            margin=self.margin,
            score=self.score,
            discount=self.discount,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_consumer_lag_profile(code: str, name: str) -> WeightedConsumerLagProfile:
    """Starts a weighted consumer lag profile in status requested."""
    return WeightedConsumerLagProfile(
        code=code,
        name=name,
        model_id="",
        grace_days=0,
        margin=0.0,
        score=0.0,
        discount=0.0,
        sequence=0,
        status=WeightedConsumerLagProfileStatus.REQUESTED,
    )


class WeightedConsumerLagProfileStore(Protocol):
    """Keeps weighted consumer lag profiles by code."""

    def find(self, code: str) -> WeightedConsumerLagProfile | None: ...

    def save(self, item: WeightedConsumerLagProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsumerLagProfile]: ...


@dataclass
class MemoryWeightedConsumerLagProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsumerLagProfile]
    order: list[str]

    def find(self, code: str) -> WeightedConsumerLagProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsumerLagProfile) -> None:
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

    def list(self) -> list[WeightedConsumerLagProfile]:
        out: list[WeightedConsumerLagProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consumer_lag_profile_store() -> WeightedConsumerLagProfileStore:
    return MemoryWeightedConsumerLagProfileStore(items={}, order=[])


@dataclass
class CachedWeightedConsumerLagProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsumerLagProfileStore
    entries: dict[str, WeightedConsumerLagProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsumerLagProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsumerLagProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsumerLagProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsumerLagProfile]:
        return self.inner.list()


def new_cached_weighted_consumer_lag_profile_store(
    inner: MemoryWeightedConsumerLagProfileStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsumerLagProfileStore:
    return CachedWeightedConsumerLagProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsumerLagProfileQuery:
    """Selects weighted consumer lag profiles. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsumerLagProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsumerLagProfile]) -> list[WeightedConsumerLagProfile]:
        matched: list[WeightedConsumerLagProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consumer_lag_profiles(
    store: WeightedConsumerLagProfileStore,
    query: WeightedConsumerLagProfileQuery,
) -> list[WeightedConsumerLagProfile]:
    return query.apply(store.list())


@dataclass
class WeightedConsumerLagProfileView:
    """How screens and exports show a weighted consumer lag profile."""

    code_text: str
    name: str
    model_id_text: str
    grace_days: str
    margin: str
    score: str
    discount: str
    sequence: str
    status_label: str


def to_weighted_consumer_lag_profile_view(item: WeightedConsumerLagProfile) -> WeightedConsumerLagProfileView:
    return WeightedConsumerLagProfileView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 40),
        model_id_text=truncate(item.model_id, 120),
        grace_days=str(item.grace_days),
        margin=format(item.margin, ".2f"),
        score=format(item.score, ".2f"),
        discount=format(item.discount, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consumer_lag_profile_views(
    items: list[WeightedConsumerLagProfile],
) -> list[WeightedConsumerLagProfileView]:
    views: list[WeightedConsumerLagProfileView] = []
    for item in items:
        views.append(to_weighted_consumer_lag_profile_view(item))
    return views


def sum_weighted_consumer_lag_profile_view(view: WeightedConsumerLagProfileView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_margin = float(view.margin)
    parsed_score = float(view.score)
    return float(parsed_grace_days) + parsed_margin + parsed_score


def weighted_consumer_lag_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70983.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70983.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_consumer_lag_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_consumer_lag_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
