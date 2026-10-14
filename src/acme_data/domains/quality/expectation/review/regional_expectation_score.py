"""Regional expectation scores: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.ledger.default_profile_ledger import DefaultProfileLedger
from acme_data.domains.quality.profile.ledger.legacy_profile_checkpoint import legacy_profile_checkpoint_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalExpectationScoreStatus(StrEnum):
    """Where a regional expectation score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalExpectationScore:
    """One regional expectation score, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    ends_at: int
    priority: int
    status: RegionalExpectationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExpectationScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalExpectationScoreStatus) -> bool:
        match self.status:
            case RegionalExpectationScoreStatus.NEW:
                match next_:
                    case RegionalExpectationScoreStatus.FAILED:
                        return True
                return False
            case RegionalExpectationScoreStatus.QUEUED:
                return next_ == RegionalExpectationScoreStatus.DONE
            case RegionalExpectationScoreStatus.RUNNING:
                match next_:
                    case RegionalExpectationScoreStatus.DONE | RegionalExpectationScoreStatus.FAILED:
                        return True
                return False
            case RegionalExpectationScoreStatus.DONE:
                match next_:
                    case RegionalExpectationScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalExpectationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional expectation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.ends_at) - float(self.priority), 2)

    def copy(self) -> RegionalExpectationScore:
        return RegionalExpectationScore(
            code=self.code,
            label=self.label,
            locale=self.locale,
            ends_at=self.ends_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_expectation_score(code: str, label: str) -> RegionalExpectationScore:
    """Starts a regional expectation score in status new."""
    return RegionalExpectationScore(
        code=code,
        label=label,
        locale="",
        ends_at=0,
        priority=0,
        status=RegionalExpectationScoreStatus.NEW,
    )


class RegionalExpectationScoreStore(Protocol):
    """Keeps regional expectation scores by code."""

    def find(self, code: str) -> RegionalExpectationScore | None: ...

    def save(self, item: RegionalExpectationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExpectationScore]: ...


@dataclass
class MemoryRegionalExpectationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExpectationScore]
    order: list[str]

    def find(self, code: str) -> RegionalExpectationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExpectationScore) -> None:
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

    def list(self) -> list[RegionalExpectationScore]:
        out: list[RegionalExpectationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_expectation_score_store() -> RegionalExpectationScoreStore:
    return MemoryRegionalExpectationScoreStore(items={}, order=[])


@dataclass
class CachedRegionalExpectationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExpectationScoreStore
    entries: dict[str, RegionalExpectationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExpectationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExpectationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExpectationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExpectationScore]:
        return self.inner.list()


def new_cached_regional_expectation_score_store(
    inner: MemoryRegionalExpectationScoreStore,
    ttl: int,
    clock: Clock,
) -> RegionalExpectationScoreStore:
    return CachedRegionalExpectationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExpectationScoreQuery:
    """Selects regional expectation scores. Empty fields match all."""

    locale: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExpectationScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExpectationScore]) -> list[RegionalExpectationScore]:
        matched: list[RegionalExpectationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_expectation_scores(
    store: RegionalExpectationScoreStore,
    query: RegionalExpectationScoreQuery,
) -> list[RegionalExpectationScore]:
    return query.apply(store.list())


class RegionalExpectationScoreAdjuster(Protocol):
    """One step of the regional expectation score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalExpectationScore, value: float) -> float: ...


@dataclass
class FlaggedRegionalExpectationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalExpectationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalExpectationScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalExpectationScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalExpectationScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalExpectationScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalExpectationScoreEngine:
    """Runs the regional expectation score steps in order and keeps a trace of each."""

    steps: list[RegionalExpectationScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalExpectationScore) -> float:
        current = item.projected_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalExpectationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_expectation_score_engine(flags: Registry) -> RegionalExpectationScoreEngine:
    return RegionalExpectationScoreEngine(
        steps=[FlaggedRegionalExpectationScoreAdjuster(flags=flags, flag="regional-expectation-score-fallback", percent=7.4), RoundingRegionalExpectationScoreAdjuster(step=5.0), CapRegionalExpectationScoreAdjuster(cap=30559.0)],
        trace=[],
        floor=2.0,
        ceiling=56668.3,
    )


@dataclass
class RegionalExpectationScoreView:
    """How screens and exports show a regional expectation score."""

    code: str
    label: str
    locale: str
    ends_at: str
    priority: str
    status_label: str


def to_regional_expectation_score_view(item: RegionalExpectationScore) -> RegionalExpectationScoreView:
    return RegionalExpectationScoreView(
        code=item.code,
        label=truncate(item.label, 120),
        locale=truncate(item.locale, 80),
        ends_at=str(item.ends_at),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_regional_expectation_score_views(
    items: list[RegionalExpectationScore],
) -> list[RegionalExpectationScoreView]:
    views: list[RegionalExpectationScoreView] = []
    for item in items:
        views.append(to_regional_expectation_score_view(item))
    return views


def sum_regional_expectation_score_view(view: RegionalExpectationScoreView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_priority = int(view.priority)
    return float(parsed_ends_at) + float(parsed_priority)


def regional_expectation_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def regional_expectation_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97293.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97293.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_expectation_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-expectation-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_profile_ledgers_for_score(items: list[DefaultProfileLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_regional_expectation_scores_from_ledger(
    items: list[DefaultProfileLedger],
) -> list[RegionalExpectationScore]:
    out: list[RegionalExpectationScore] = []
    for item in items:
        derived = new_regional_expectation_score(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_regional_expectation_score(item: RegionalExpectationScore) -> float:
    return legacy_profile_checkpoint_weight(2, True)
