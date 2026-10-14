"""Training run scores: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TrainingRunScoreStatus(StrEnum):
    """Where a training run score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunScore:
    """A training run score as the training run team keeps it."""

    code: str
    name: str
    version: int
    summary: str
    limit: int
    pinned: bool
    archived: bool
    quantity: int
    title: str
    status: TrainingRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunScoreStatus) -> bool:
        match self.status:
            case TrainingRunScoreStatus.IDLE:
                match next_:
                    case TrainingRunScoreStatus.WARMING | TrainingRunScoreStatus.STOPPED:
                        return True
                return False
            case TrainingRunScoreStatus.WARMING:
                match next_:
                    case TrainingRunScoreStatus.DRAINING:
                        return True
                return False
            case TrainingRunScoreStatus.READY:
                return next_ == TrainingRunScoreStatus.DRAINING or next_ == TrainingRunScoreStatus.STOPPED
            case TrainingRunScoreStatus.DRAINING:
                match next_:
                    case TrainingRunScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.version) + float(self.limit), 2)

    def copy(self) -> TrainingRunScore:
        return TrainingRunScore(
            code=self.code,
            name=self.name,
            version=self.version,
            summary=self.summary,
            limit=self.limit,
            pinned=self.pinned,
            archived=self.archived,
            quantity=self.quantity,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_score(code: str, name: str) -> TrainingRunScore:
    """Starts a training run score in status idle."""
    return TrainingRunScore(
        code=code,
        name=name,
        version=0,
        summary="",
        limit=0,
        pinned=False,
        archived=False,
        quantity=0,
        title="",
        status=TrainingRunScoreStatus.IDLE,
    )


class TrainingRunScoreStore(Protocol):
    """Keeps training run scores by code."""

    def find(self, code: str) -> TrainingRunScore | None: ...

    def save(self, item: TrainingRunScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunScore]: ...


@dataclass
class MemoryTrainingRunScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunScore]
    order: list[str]

    def find(self, code: str) -> TrainingRunScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunScore) -> None:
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

    def list(self) -> list[TrainingRunScore]:
        out: list[TrainingRunScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_score_store() -> TrainingRunScoreStore:
    return MemoryTrainingRunScoreStore(items={}, order=[])


@dataclass
class CachedTrainingRunScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunScoreStore
    entries: dict[str, TrainingRunScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunScore]:
        return self.inner.list()


def new_cached_training_run_score_store(
    inner: MemoryTrainingRunScoreStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunScoreStore:
    return CachedTrainingRunScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunScoreQuery:
    """Selects training run scores. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunScore]) -> list[TrainingRunScore]:
        matched: list[TrainingRunScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_scores(store: TrainingRunScoreStore, query: TrainingRunScoreQuery) -> list[TrainingRunScore]:
    return query.apply(store.list())


def normalize_training_run_score_code(code: str) -> str:
    """Puts a training run score code in its canonical TRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRS-"):
        return clean
    return f"TRS-{clean.replace(' ', '-')}"


def training_run_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33638.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33638.0:
            break
        spent += amount
        accepted += 1
    return accepted


def training_run_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
