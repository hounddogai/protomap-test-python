"""Seasonal dead letter scores: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalDeadLetterScoreStatus(StrEnum):
    """Where a seasonal dead letter score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalDeadLetterScore:
    """The record of a seasonal dead letter score and its current status."""

    code: str
    name: str
    window_days: int
    dataset_id: str
    reviewer: str
    updated_at: int
    timezone: str
    status: SeasonalDeadLetterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDeadLetterScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDeadLetterScoreStatus) -> bool:
        match self.status:
            case SeasonalDeadLetterScoreStatus.IDLE:
                return next_ == SeasonalDeadLetterScoreStatus.DRAINING
            case SeasonalDeadLetterScoreStatus.WARMING:
                return next_ == SeasonalDeadLetterScoreStatus.READY or next_ == SeasonalDeadLetterScoreStatus.STOPPED
            case SeasonalDeadLetterScoreStatus.READY:
                match next_:
                    case SeasonalDeadLetterScoreStatus.DRAINING | SeasonalDeadLetterScoreStatus.STOPPED:
                        return True
                return False
            case SeasonalDeadLetterScoreStatus.DRAINING:
                match next_:
                    case SeasonalDeadLetterScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDeadLetterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dead letter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.window_days) * float(self.updated_at), 2)

    def copy(self) -> SeasonalDeadLetterScore:
        return SeasonalDeadLetterScore(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            updated_at=self.updated_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_dead_letter_score(code: str, name: str) -> SeasonalDeadLetterScore:
    """Starts a seasonal dead letter score in status idle."""
    return SeasonalDeadLetterScore(
        code=code,
        name=name,
        window_days=0,
        dataset_id="",
        reviewer="",
        updated_at=0,
        timezone="",
        status=SeasonalDeadLetterScoreStatus.IDLE,
    )


class SeasonalDeadLetterScoreRule(Protocol):
    """A rule a seasonal dead letter score must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDeadLetterScore) -> list[str]: ...


@dataclass
class SeasonalDeadLetterScoreCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDeadLetterScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDeadLetterScoreWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDeadLetterScore) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDeadLetterScoreDatasetIdLengthRule:
    max_length: int

    def check(self, item: SeasonalDeadLetterScore) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDeadLetterScoreUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDeadLetterScore) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDeadLetterScoreRequiredNameRule:
    message: str

    def check(self, item: SeasonalDeadLetterScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDeadLetterScoreValidator:
    """Runs every rule of a seasonal dead letter score."""

    rules: list[SeasonalDeadLetterScoreRule]

    def validate(self, item: SeasonalDeadLetterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalDeadLetterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDeadLetterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dead_letter_score_validator() -> SeasonalDeadLetterScoreValidator:
    return SeasonalDeadLetterScoreValidator(
        rules=[SeasonalDeadLetterScoreCodePrefixRule(prefix="ACM"), SeasonalDeadLetterScoreWindowDaysRangeRule(min=64, max=1000), SeasonalDeadLetterScoreDatasetIdLengthRule(max_length=255), SeasonalDeadLetterScoreUpdatedAtRangeRule(min=86400, max=86400), SeasonalDeadLetterScoreRequiredNameRule(message="seasonal dead letter score needs an entry")],
    )


class SeasonalDeadLetterScoreStore(Protocol):
    """Keeps seasonal dead letter scores by code."""

    def find(self, code: str) -> SeasonalDeadLetterScore | None: ...

    def save(self, item: SeasonalDeadLetterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDeadLetterScore]: ...


@dataclass
class MemorySeasonalDeadLetterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDeadLetterScore]
    order: list[str]

    def find(self, code: str) -> SeasonalDeadLetterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDeadLetterScore) -> None:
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

    def list(self) -> list[SeasonalDeadLetterScore]:
        out: list[SeasonalDeadLetterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dead_letter_score_store() -> SeasonalDeadLetterScoreStore:
    return MemorySeasonalDeadLetterScoreStore(items={}, order=[])


@dataclass
class CachedSeasonalDeadLetterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDeadLetterScoreStore
    entries: dict[str, SeasonalDeadLetterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDeadLetterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDeadLetterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDeadLetterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDeadLetterScore]:
        return self.inner.list()


def new_cached_seasonal_dead_letter_score_store(
    inner: MemorySeasonalDeadLetterScoreStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDeadLetterScoreStore:
    return CachedSeasonalDeadLetterScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDeadLetterScoreQuery:
    """Selects seasonal dead letter scores. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDeadLetterScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDeadLetterScore]) -> list[SeasonalDeadLetterScore]:
        matched: list[SeasonalDeadLetterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dead_letter_scores(
    store: SeasonalDeadLetterScoreStore,
    query: SeasonalDeadLetterScoreQuery,
) -> list[SeasonalDeadLetterScore]:
    return query.apply(store.list())


def classify_seasonal_dead_letter_score(score: float) -> str:
    """Names the band a seasonal dead letter score score falls in."""
    if score < 50.1:
        return "critical"
    if score < 72.8:
        return "low"
    if score < 87.5:
        return "elevated"
    return "ok"


def normalize_seasonal_dead_letter_score_code(code: str) -> str:
    """Puts a seasonal dead letter score code in its canonical SDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDLS-"):
        return clean
    return f"SDLS-{clean.replace(' ', '-')}"


def seasonal_dead_letter_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74637.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74637.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_dead_letter_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-dead-letter-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
