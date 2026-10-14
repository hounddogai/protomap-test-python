"""Parameter scores: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ParameterScoreStatus(StrEnum):
    """Where a parameter score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterScore:
    """The record of a parameter score and its current status."""

    code: str
    title: str
    batch_size: int
    updated_at: int
    notes: str
    status: ParameterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterScoreStatus) -> bool:
        match self.status:
            case ParameterScoreStatus.DRAFT:
                match next_:
                    case ParameterScoreStatus.CLOSED:
                        return True
                return False
            case ParameterScoreStatus.PENDING:
                match next_:
                    case ParameterScoreStatus.ACTIVE | ParameterScoreStatus.SUSPENDED:
                        return True
                return False
            case ParameterScoreStatus.ACTIVE:
                match next_:
                    case ParameterScoreStatus.SUSPENDED | ParameterScoreStatus.CLOSED:
                        return True
                return False
            case ParameterScoreStatus.SUSPENDED:
                return next_ == ParameterScoreStatus.CLOSED
        return False

    def move_to(self, next_: ParameterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'parameter score'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) - float(self.batch_size), 2)

    def copy(self) -> ParameterScore:
        return ParameterScore(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_score(code: str, title: str) -> ParameterScore:
    """Starts a parameter score in status draft."""
    return ParameterScore(
        code=code,
        title=title,
        batch_size=0,
        updated_at=0,
        notes="",
        status=ParameterScoreStatus.DRAFT,
    )


class ParameterScoreRule(Protocol):
    """A rule a parameter score must pass. Check returns its problems, or none."""

    def check(self, item: ParameterScore) -> list[str]: ...


@dataclass
class ParameterScoreRequiredCodeRule:
    message: str

    def check(self, item: ParameterScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterScoreAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ParameterScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is not allowed"]
        return []


@dataclass
class ParameterScoreCodeLengthRule:
    max_length: int

    def check(self, item: ParameterScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterScoreValidator:
    """Runs every rule of a parameter score."""

    rules: list[ParameterScoreRule]

    def validate(self, item: ParameterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_score_validator() -> ParameterScoreValidator:
    return ParameterScoreValidator(
        rules=[ParameterScoreRequiredCodeRule(message="parameter score needs this field"), ParameterScoreAllowedNotesRule(allowed=[]), ParameterScoreCodeLengthRule(max_length=64)],
    )


class ParameterScoreStore(Protocol):
    """Keeps parameter scores by code."""

    def find(self, code: str) -> ParameterScore | None: ...

    def save(self, item: ParameterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterScore]: ...


@dataclass
class MemoryParameterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterScore]
    order: list[str]

    def find(self, code: str) -> ParameterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterScore) -> None:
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

    def list(self) -> list[ParameterScore]:
        out: list[ParameterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_score_store() -> ParameterScoreStore:
    return MemoryParameterScoreStore(items={}, order=[])


@dataclass
class CachedParameterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterScoreStore
    entries: dict[str, ParameterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterScore]:
        return self.inner.list()


def new_cached_parameter_score_store(
    inner: MemoryParameterScoreStore,
    ttl: int,
    clock: Clock,
) -> ParameterScoreStore:
    return CachedParameterScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterScoreQuery:
    """Selects parameter scores. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterScore]) -> list[ParameterScore]:
        matched: list[ParameterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_scores(store: ParameterScoreStore, query: ParameterScoreQuery) -> list[ParameterScore]:
    return query.apply(store.list())


def parameter_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def parameter_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_parameter_score(score: float) -> str:
    """Names the band a parameter score score falls in."""
    if score < 30.8:
        return "critical"
    if score < 81.4:
        return "low"
    return "ok"
