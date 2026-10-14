"""Rollback exceptions: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.policy.feature_view_policy import feature_view_policy_weight
from acme_data.domains.mlops.feature_view.policy.pending_feature_view_claim import PendingFeatureViewClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackExceptionStatus(StrEnum):
    """Where a rollback exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackException:
    """One rollback exception, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    updated_at: int
    revision: int
    external_ref: str
    pinned: bool
    timezone: str
    ratio: float
    status: RollbackExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackExceptionStatus) -> bool:
        match self.status:
            case RollbackExceptionStatus.PROPOSED:
                return next_ == RollbackExceptionStatus.APPROVED
            case RollbackExceptionStatus.APPROVED:
                return next_ == RollbackExceptionStatus.REJECTED or next_ == RollbackExceptionStatus.WITHDRAWN
            case RollbackExceptionStatus.REJECTED:
                return next_ == RollbackExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollbackExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(self.ratio - float(self.duration_minutes), 2)

    def copy(self) -> RollbackException:
        return RollbackException(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            revision=self.revision,
            external_ref=self.external_ref,
            pinned=self.pinned,
            timezone=self.timezone,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rollback_exception(code: str, title: str) -> RollbackException:
    """Starts a rollback exception in status proposed."""
    return RollbackException(
        code=code,
        title=title,
        duration_minutes=0,
        updated_at=0,
        revision=0,
        external_ref="",
        pinned=False,
        timezone="",
        ratio=0.0,
        status=RollbackExceptionStatus.PROPOSED,
    )


class RollbackExceptionStore(Protocol):
    """Keeps rollback exceptions by code."""

    def find(self, code: str) -> RollbackException | None: ...

    def save(self, item: RollbackException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackException]: ...


@dataclass
class MemoryRollbackExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackException]
    order: list[str]

    def find(self, code: str) -> RollbackException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackException) -> None:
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

    def list(self) -> list[RollbackException]:
        out: list[RollbackException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_exception_store() -> RollbackExceptionStore:
    return MemoryRollbackExceptionStore(items={}, order=[])


@dataclass
class CachedRollbackExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackExceptionStore
    entries: dict[str, RollbackException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackException]:
        return self.inner.list()


def new_cached_rollback_exception_store(
    inner: MemoryRollbackExceptionStore,
    ttl: int,
    clock: Clock,
) -> RollbackExceptionStore:
    return CachedRollbackExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackExceptionQuery:
    """Selects rollback exceptions. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackException]) -> list[RollbackException]:
        matched: list[RollbackException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_exceptions(
    store: RollbackExceptionStore,
    query: RollbackExceptionQuery,
) -> list[RollbackException]:
    return query.apply(store.list())


class RollbackExceptionStep(Protocol):
    """One step of the rollback exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackException, value: float) -> float: ...


@dataclass
class CapRollbackExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackExceptionRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: RollbackException, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentRollbackExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollbackExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollbackExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollbackExceptionEngine:
    """Runs the rollback exception steps in order and keeps a trace of each."""

    steps: list[RollbackExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollbackException) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rollback_exception_engine() -> RollbackExceptionEngine:
    return RollbackExceptionEngine(
        steps=[CapRollbackExceptionAdjuster(cap=5112.0), RollbackExceptionRevisionOffsetAdjuster(weight=1.33), PercentRollbackExceptionAdjuster(percent=-5.0), RoundingRollbackExceptionAdjuster(step=0.25), TieredRollbackExceptionAdjuster(bounds=[4776.0, 6591.0], rates=[1.05, 0.84])],
        trace=[],
        floor=3.0,
        ceiling=9271.6,
    )


@dataclass
class RollbackExceptionReport:
    """Totals of rollback exceptions by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rollback_exception_report(
    title: str,
    items: list[RollbackException],
    clock: Clock,
) -> RollbackExceptionReport:
    groups: dict[str, list[RollbackException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollbackException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return RollbackExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26619.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26619.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rollback_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_feature_view_claims_for_exception(items: list[PendingFeatureViewClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_rollback_exceptions_from_claim(items: list[PendingFeatureViewClaim]) -> list[RollbackException]:
    out: list[RollbackException] = []
    for item in items:
        derived = new_rollback_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_rollback_exception(item: RollbackException) -> float:
    return feature_view_policy_weight(2, True)
