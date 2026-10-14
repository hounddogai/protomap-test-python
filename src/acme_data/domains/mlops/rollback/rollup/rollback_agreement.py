"""Rollback agreements: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.estimate.lenient_rollback_bundle import lenient_rollback_bundle_bucket
from acme_data.domains.mlops.rollback.estimate.lenient_rollback_estimate import LenientRollbackEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackAgreementStatus(StrEnum):
    """Where a rollback agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackAgreement:
    """One rollback agreement, with what the planners need to act on it."""

    code: str
    label: str
    partition: str
    ends_at: int
    description: str
    rate: float
    reviewer: str
    timezone: str
    external_ref: str
    amount: float
    status: RollbackAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackAgreementStatus) -> bool:
        match self.status:
            case RollbackAgreementStatus.PROPOSED:
                match next_:
                    case RollbackAgreementStatus.APPROVED | RollbackAgreementStatus.WITHDRAWN:
                        return True
                return False
            case RollbackAgreementStatus.APPROVED:
                match next_:
                    case RollbackAgreementStatus.REJECTED:
                        return True
                return False
            case RollbackAgreementStatus.REJECTED:
                match next_:
                    case RollbackAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rollback agreement'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.ends_at) + self.amount, 2)

    def copy(self) -> RollbackAgreement:
        return RollbackAgreement(
            code=self.code,
            label=self.label,
            partition=self.partition,
            ends_at=self.ends_at,
            description=self.description,
            rate=self.rate,
            reviewer=self.reviewer,
            timezone=self.timezone,
            external_ref=self.external_ref,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_agreement(code: str, label: str) -> RollbackAgreement:
    """Starts a rollback agreement in status proposed."""
    return RollbackAgreement(
        code=code,
        label=label,
        partition="",
        ends_at=0,
        description="",
        rate=0.0,
        reviewer="",
        timezone="",
        external_ref="",
        amount=0.0,
        status=RollbackAgreementStatus.PROPOSED,
    )


class RollbackAgreementStore(Protocol):
    """Keeps rollback agreements by code."""

    def find(self, code: str) -> RollbackAgreement | None: ...

    def save(self, item: RollbackAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackAgreement]: ...


@dataclass
class MemoryRollbackAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackAgreement]
    order: list[str]

    def find(self, code: str) -> RollbackAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackAgreement) -> None:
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

    def list(self) -> list[RollbackAgreement]:
        out: list[RollbackAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_agreement_store() -> RollbackAgreementStore:
    return MemoryRollbackAgreementStore(items={}, order=[])


@dataclass
class CachedRollbackAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackAgreementStore
    entries: dict[str, RollbackAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackAgreement]:
        return self.inner.list()


def new_cached_rollback_agreement_store(
    inner: MemoryRollbackAgreementStore,
    ttl: int,
    clock: Clock,
) -> RollbackAgreementStore:
    return CachedRollbackAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackAgreementQuery:
    """Selects rollback agreements. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackAgreement]) -> list[RollbackAgreement]:
        matched: list[RollbackAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_agreements(
    store: RollbackAgreementStore,
    query: RollbackAgreementQuery,
) -> list[RollbackAgreement]:
    return query.apply(store.list())


class RollbackAgreementStep(Protocol):
    """One step of the rollback agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackAgreement, value: float) -> float: ...


@dataclass
class FlaggedRollbackAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollbackAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelRollbackAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollbackAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollbackAgreementRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: RollbackAgreement, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentRollbackAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackAgreementEngine:
    """Runs the rollback agreement steps in order and keeps a trace of each."""

    steps: list[RollbackAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollbackAgreement) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rollback_agreement_engine(flags: Registry) -> RollbackAgreementEngine:
    return RollbackAgreementEngine(
        steps=[FlaggedRollbackAgreementAdjuster(flags=flags, flag="rollback-agreement-legacy", percent=0.0), TieredRollbackAgreementAdjuster(bounds=[8085.0, 8955.0, 9112.0], rates=[0.93, 0.88, 1.19]), LabelRollbackAgreementAdjuster(factors={"south": 1.23}), RollbackAgreementRateOffsetAdjuster(weight=0.31), PercentRollbackAgreementAdjuster(percent=15.5)],
        trace=[],
        floor=3.1,
        ceiling=11469.6,
    )


@dataclass
class RollbackAgreementReport:
    """Totals of rollback agreements by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rollback_agreement_report(
    title: str,
    items: list[RollbackAgreement],
    clock: Clock,
) -> RollbackAgreementReport:
    groups: dict[str, list[RollbackAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollbackAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return RollbackAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_rollback_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_rollback_estimates_for_agreement(items: list[LenientRollbackEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rollback_agreements_from_estimate(items: list[LenientRollbackEstimate]) -> list[RollbackAgreement]:
    out: list[RollbackAgreement] = []
    for item in items:
        derived = new_rollback_agreement(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_rollback_agreement(item: RollbackAgreement) -> str:
    return lenient_rollback_bundle_bucket(item.effective_exposure())
