"""Weighted parameter thresholds: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class WeightedParameterThresholdStatus(StrEnum):
    """Where a weighted parameter threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedParameterThreshold:
    """One weighted parameter threshold, with what the planners need to act on it."""

    code: str
    name: str
    budget: float
    floor_value: float
    quantity: int
    external_ref: str
    duration_minutes: int
    archived: bool
    dataset_id: str
    status: WeightedParameterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedParameterThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedParameterThresholdStatus) -> bool:
        match self.status:
            case WeightedParameterThresholdStatus.IDLE:
                match next_:
                    case WeightedParameterThresholdStatus.WARMING | WeightedParameterThresholdStatus.STOPPED:
                        return True
                return False
            case WeightedParameterThresholdStatus.WARMING:
                return next_ == WeightedParameterThresholdStatus.READY or next_ == WeightedParameterThresholdStatus.STOPPED
            case WeightedParameterThresholdStatus.READY:
                match next_:
                    case WeightedParameterThresholdStatus.DRAINING | WeightedParameterThresholdStatus.STOPPED:
                        return True
                return False
            case WeightedParameterThresholdStatus.DRAINING:
                return next_ == WeightedParameterThresholdStatus.STOPPED
        return False

    def move_to(self, next_: WeightedParameterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted parameter threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted parameter threshold'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) - self.floor_value, 2)

    def copy(self) -> WeightedParameterThreshold:
        return WeightedParameterThreshold(
            code=self.code,
            name=self.name,
            budget=self.budget,
            floor_value=self.floor_value,
            quantity=self.quantity,
            external_ref=self.external_ref,
            duration_minutes=self.duration_minutes,
            archived=self.archived,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_parameter_threshold(code: str, name: str) -> WeightedParameterThreshold:
    """Starts a weighted parameter threshold in status idle."""
    return WeightedParameterThreshold(
        code=code,
        name=name,
        budget=0.0,
        floor_value=0.0,
        quantity=0,
        external_ref="",
        duration_minutes=0,
        archived=False,
        dataset_id="",
        status=WeightedParameterThresholdStatus.IDLE,
    )


class WeightedParameterThresholdStore(Protocol):
    """Keeps weighted parameter thresholds by code."""

    def find(self, code: str) -> WeightedParameterThreshold | None: ...

    def save(self, item: WeightedParameterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedParameterThreshold]: ...


@dataclass
class MemoryWeightedParameterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedParameterThreshold]
    order: list[str]

    def find(self, code: str) -> WeightedParameterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedParameterThreshold) -> None:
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

    def list(self) -> list[WeightedParameterThreshold]:
        out: list[WeightedParameterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_parameter_threshold_store() -> WeightedParameterThresholdStore:
    return MemoryWeightedParameterThresholdStore(items={}, order=[])


@dataclass
class CachedWeightedParameterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedParameterThresholdStore
    entries: dict[str, WeightedParameterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedParameterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedParameterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedParameterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedParameterThreshold]:
        return self.inner.list()


def new_cached_weighted_parameter_threshold_store(
    inner: MemoryWeightedParameterThresholdStore,
    ttl: int,
    clock: Clock,
) -> WeightedParameterThresholdStore:
    return CachedWeightedParameterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedParameterThresholdQuery:
    """Selects weighted parameter thresholds. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedParameterThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedParameterThreshold]) -> list[WeightedParameterThreshold]:
        matched: list[WeightedParameterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_parameter_thresholds(
    store: WeightedParameterThresholdStore,
    query: WeightedParameterThresholdQuery,
) -> list[WeightedParameterThreshold]:
    return query.apply(store.list())


@dataclass
class WeightedParameterThresholdView:
    """How screens and exports show a weighted parameter threshold."""

    code: str
    name: str
    budget: str
    floor_value_text: str
    quantity_text: str
    external_ref: str
    duration_minutes: str
    archived: str
    dataset_id_text: str
    status_label: str


def to_weighted_parameter_threshold_view(item: WeightedParameterThreshold) -> WeightedParameterThresholdView:
    return WeightedParameterThresholdView(
        code=item.code,
        name=item.name,
        budget=format(item.budget, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        quantity_text=str(item.quantity),
        external_ref=item.external_ref,
        duration_minutes=str(item.duration_minutes),
        archived=f"{item.archived}",
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_parameter_threshold_views(
    items: list[WeightedParameterThreshold],
) -> list[WeightedParameterThresholdView]:
    views: list[WeightedParameterThresholdView] = []
    for item in items:
        views.append(to_weighted_parameter_threshold_view(item))
    return views


def sum_weighted_parameter_threshold_view(view: WeightedParameterThresholdView) -> float:
    parsed_budget = float(view.budget)
    parsed_floor_value = float(view.floor_value_text)
    parsed_quantity = int(view.quantity_text)
    return parsed_budget + parsed_floor_value + float(parsed_quantity)


def weighted_parameter_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_weighted_parameter_threshold_code(code: str) -> str:
    """Puts a weighted parameter threshold code in its canonical WPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPT-"):
        return clean
    return f"WPT-{clean.replace(' ', '-')}"
