"""Consumer lag scores: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ConsumerLagScoreStatus(StrEnum):
    """Where a consumer lag score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagScore:
    """The record of a consumer lag score and its current status."""

    code: str
    name: str
    budget: float
    currency: str
    expires_at: int
    status: ConsumerLagScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagScoreStatus) -> bool:
        match self.status:
            case ConsumerLagScoreStatus.DRAFT:
                match next_:
                    case ConsumerLagScoreStatus.PENDING | ConsumerLagScoreStatus.SUSPENDED:
                        return True
                return False
            case ConsumerLagScoreStatus.PENDING:
                return next_ == ConsumerLagScoreStatus.ACTIVE or next_ == ConsumerLagScoreStatus.CLOSED
            case ConsumerLagScoreStatus.ACTIVE:
                return next_ == ConsumerLagScoreStatus.SUSPENDED
            case ConsumerLagScoreStatus.SUSPENDED:
                match next_:
                    case ConsumerLagScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.expires_at) * self.budget, 2)

    def copy(self) -> ConsumerLagScore:
        return ConsumerLagScore(
            code=self.code,
            name=self.name,
            budget=self.budget,
            currency=self.currency,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_score(code: str, name: str) -> ConsumerLagScore:
    """Starts a consumer lag score in status draft."""
    return ConsumerLagScore(
        code=code,
        name=name,
        budget=0.0,
        currency="",
        expires_at=0,
        status=ConsumerLagScoreStatus.DRAFT,
    )


class ConsumerLagScoreRule(Protocol):
    """A rule a consumer lag score must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagScore) -> list[str]: ...


@dataclass
class ConsumerLagScoreRequiredCurrencyRule:
    message: str

    def check(self, item: ConsumerLagScore) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagScoreAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ConsumerLagScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is above maximum"]
        return []


@dataclass
class ConsumerLagScoreNameLengthRule:
    max_length: int

    def check(self, item: ConsumerLagScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagScoreCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagScoreExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagScore) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagScoreValidator:
    """Runs every rule of a consumer lag score."""

    rules: list[ConsumerLagScoreRule]

    def validate(self, item: ConsumerLagScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_score_validator() -> ConsumerLagScoreValidator:
    return ConsumerLagScoreValidator(
        rules=[ConsumerLagScoreRequiredCurrencyRule(message="consumer lag score needs this field"), ConsumerLagScoreAllowedCurrencyRule(allowed=[]), ConsumerLagScoreNameLengthRule(max_length=86400), ConsumerLagScoreCodeLengthRule(max_length=120), ConsumerLagScoreExpiresAtRangeRule(min=255, max=1000)],
    )


class ConsumerLagScoreStore(Protocol):
    """Keeps consumer lag scores by code."""

    def find(self, code: str) -> ConsumerLagScore | None: ...

    def save(self, item: ConsumerLagScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagScore]: ...


@dataclass
class MemoryConsumerLagScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagScore]
    order: list[str]

    def find(self, code: str) -> ConsumerLagScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagScore) -> None:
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

    def list(self) -> list[ConsumerLagScore]:
        out: list[ConsumerLagScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_score_store() -> ConsumerLagScoreStore:
    return MemoryConsumerLagScoreStore(items={}, order=[])


@dataclass
class CachedConsumerLagScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagScoreStore
    entries: dict[str, ConsumerLagScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagScore]:
        return self.inner.list()


def new_cached_consumer_lag_score_store(
    inner: MemoryConsumerLagScoreStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagScoreStore:
    return CachedConsumerLagScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagScoreQuery:
    """Selects consumer lag scores. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagScore]) -> list[ConsumerLagScore]:
        matched: list[ConsumerLagScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_scores(store: ConsumerLagScoreStore, query: ConsumerLagScoreQuery) -> list[ConsumerLagScore]:
    return query.apply(store.list())


@dataclass
class ConsumerLagScoreView:
    """How screens and exports show a consumer lag score."""

    code: str
    name: str
    budget: str
    currency: str
    expires_at: str
    status_label: str


def to_consumer_lag_score_view(item: ConsumerLagScore) -> ConsumerLagScoreView:
    return ConsumerLagScoreView(
        code=truncate(item.code, 40),
        name=item.name,
        budget=format(item.budget, ".2f"),
        currency=item.currency,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_score_views(items: list[ConsumerLagScore]) -> list[ConsumerLagScoreView]:
    views: list[ConsumerLagScoreView] = []
    for item in items:
        views.append(to_consumer_lag_score_view(item))
    return views


def sum_consumer_lag_score_view(view: ConsumerLagScoreView) -> float:
    parsed_budget = float(view.budget)
    parsed_expires_at = int(view.expires_at)
    return parsed_budget + float(parsed_expires_at)


def merge_consumer_lag_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consumer_lag_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
