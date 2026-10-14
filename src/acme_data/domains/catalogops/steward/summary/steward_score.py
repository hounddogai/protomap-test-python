"""Steward scores: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StewardScoreStatus(StrEnum):
    """Where a steward score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardScore:
    """The record of a steward score and its current status."""

    code: str
    title: str
    locale: str
    label: str
    expires_at: int
    threshold: float
    phone: str
    capacity: int
    dataset_id: str
    status: StewardScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardScoreStatus) -> bool:
        match self.status:
            case StewardScoreStatus.CREATED:
                return next_ == StewardScoreStatus.VALIDATED or next_ == StewardScoreStatus.RETIRED
            case StewardScoreStatus.VALIDATED:
                match next_:
                    case StewardScoreStatus.RETIRED:
                        return True
                return False
            case StewardScoreStatus.PUBLISHED:
                match next_:
                    case StewardScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.expires_at) + self.threshold, 2)

    def copy(self) -> StewardScore:
        return StewardScore(
            code=self.code,
            title=self.title,
            locale=self.locale,
            label=self.label,
            expires_at=self.expires_at,
            threshold=self.threshold,
            phone=self.phone,
            capacity=self.capacity,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_steward_score(code: str, title: str) -> StewardScore:
    """Starts a steward score in status created."""
    return StewardScore(
        code=code,
        title=title,
        locale="",
        label="",
        expires_at=0,
        threshold=0.0,
        phone="",
        capacity=0,
        dataset_id="",
        status=StewardScoreStatus.CREATED,
    )


class StewardScoreStore(Protocol):
    """Keeps steward scores by code."""

    def find(self, code: str) -> StewardScore | None: ...

    def save(self, item: StewardScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardScore]: ...


@dataclass
class MemoryStewardScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardScore]
    order: list[str]

    def find(self, code: str) -> StewardScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardScore) -> None:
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

    def list(self) -> list[StewardScore]:
        out: list[StewardScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_score_store() -> StewardScoreStore:
    return MemoryStewardScoreStore(items={}, order=[])


@dataclass
class CachedStewardScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardScoreStore
    entries: dict[str, StewardScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardScore]:
        return self.inner.list()


def new_cached_steward_score_store(inner: MemoryStewardScoreStore, ttl: int, clock: Clock) -> StewardScoreStore:
    return CachedStewardScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardScoreQuery:
    """Selects steward scores. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardScore]) -> list[StewardScore]:
        matched: list[StewardScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_scores(store: StewardScoreStore, query: StewardScoreQuery) -> list[StewardScore]:
    return query.apply(store.list())


@dataclass
class StewardScoreView:
    """How screens and exports show a steward score."""

    code: str
    title: str
    locale: str
    label: str
    expires_at: str
    threshold_text: str
    phone: str
    capacity: str
    dataset_id: str
    status_label: str


def to_steward_score_view(item: StewardScore) -> StewardScoreView:
    return StewardScoreView(
        code=item.code,
        title=item.title,
        locale=item.locale,
        label=item.label,
        expires_at=str(item.expires_at),
        threshold_text=format(item.threshold, ".2f"),
        phone=truncate(item.phone, 120),
        capacity=str(item.capacity),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_steward_score_views(items: list[StewardScore]) -> list[StewardScoreView]:
    views: list[StewardScoreView] = []
    for item in items:
        views.append(to_steward_score_view(item))
    return views


def sum_steward_score_view(view: StewardScoreView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_threshold = float(view.threshold_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_expires_at) + parsed_threshold + float(parsed_capacity)


def steward_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_steward_score_code(code: str) -> str:
    """Puts a steward score code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"


def steward_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
