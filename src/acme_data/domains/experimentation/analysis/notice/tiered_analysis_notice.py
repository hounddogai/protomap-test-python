"""Tiered analysis notices: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.notice.fallback_guardrail_notice import (
    FallbackGuardrailNotice,
    fallback_guardrail_notice_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredAnalysisNoticeStatus(StrEnum):
    """Where a tiered analysis notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredAnalysisNotice:
    """One tiered analysis notice, with what the planners need to act on it."""

    code: str
    name: str
    budget: float
    phone: str
    accuracy: float
    status: TieredAnalysisNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAnalysisNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredAnalysisNoticeStatus) -> bool:
        match self.status:
            case TieredAnalysisNoticeStatus.PROPOSED:
                return next_ == TieredAnalysisNoticeStatus.APPROVED or next_ == TieredAnalysisNoticeStatus.REJECTED
            case TieredAnalysisNoticeStatus.APPROVED:
                return next_ == TieredAnalysisNoticeStatus.REJECTED
            case TieredAnalysisNoticeStatus.REJECTED:
                match next_:
                    case TieredAnalysisNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredAnalysisNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered analysis notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered analysis notice'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.budget + self.accuracy, 2)

    def copy(self) -> TieredAnalysisNotice:
        return TieredAnalysisNotice(
            code=self.code,
            name=self.name,
            budget=self.budget,
            phone=self.phone,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_analysis_notice(code: str, name: str) -> TieredAnalysisNotice:
    """Starts a tiered analysis notice in status proposed."""
    return TieredAnalysisNotice(
        code=code,
        name=name,
        budget=0.0,
        phone="",
        accuracy=0.0,
        status=TieredAnalysisNoticeStatus.PROPOSED,
    )


class TieredAnalysisNoticeStore(Protocol):
    """Keeps tiered analysis notices by code."""

    def find(self, code: str) -> TieredAnalysisNotice | None: ...

    def save(self, item: TieredAnalysisNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredAnalysisNotice]: ...


@dataclass
class MemoryTieredAnalysisNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredAnalysisNotice]
    order: list[str]

    def find(self, code: str) -> TieredAnalysisNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredAnalysisNotice) -> None:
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

    def list(self) -> list[TieredAnalysisNotice]:
        out: list[TieredAnalysisNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_analysis_notice_store() -> TieredAnalysisNoticeStore:
    return MemoryTieredAnalysisNoticeStore(items={}, order=[])


@dataclass
class CachedTieredAnalysisNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredAnalysisNoticeStore
    entries: dict[str, TieredAnalysisNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredAnalysisNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredAnalysisNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredAnalysisNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredAnalysisNotice]:
        return self.inner.list()


def new_cached_tiered_analysis_notice_store(
    inner: MemoryTieredAnalysisNoticeStore,
    ttl: int,
    clock: Clock,
) -> TieredAnalysisNoticeStore:
    return CachedTieredAnalysisNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredAnalysisNoticeQuery:
    """Selects tiered analysis notices. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredAnalysisNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredAnalysisNotice]) -> list[TieredAnalysisNotice]:
        matched: list[TieredAnalysisNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_analysis_notices(
    store: TieredAnalysisNoticeStore,
    query: TieredAnalysisNoticeQuery,
) -> list[TieredAnalysisNotice]:
    return query.apply(store.list())


class TieredAnalysisNoticeFactor(Protocol):
    """One step of the tiered analysis notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAnalysisNotice, value: float) -> float: ...


@dataclass
class RoundingTieredAnalysisNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredAnalysisNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredAnalysisNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredAnalysisNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredAnalysisNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredAnalysisNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredAnalysisNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredAnalysisNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredAnalysisNoticeEngine:
    """Runs the tiered analysis notice steps in order and keeps a trace of each."""

    steps: list[TieredAnalysisNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredAnalysisNotice) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[TieredAnalysisNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_analysis_notice_engine() -> TieredAnalysisNoticeEngine:
    return TieredAnalysisNoticeEngine(
        steps=[RoundingTieredAnalysisNoticeAdjuster(step=0.5), PercentTieredAnalysisNoticeAdjuster(percent=-9.9), CapTieredAnalysisNoticeAdjuster(cap=44401.0), TieredTieredAnalysisNoticeAdjuster(bounds=[552.0, 3165.0], rates=[0.96, 1.18])],
        trace=[],
        floor=3.6,
        ceiling=93670.4,
    )


def classify_tiered_analysis_notice(score: float) -> str:
    """Names the band a tiered analysis notice score falls in."""
    if score < 30.5:
        return "watch"
    if score < 31.0:
        return "ok"
    if score < 54.1:
        return "critical"
    if score < 66.4:
        return "elevated"
    return "low"


def merge_tiered_analysis_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_analysis_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51711.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51711.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_analysis_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_fallback_guardrail_notices_for_notice(items: list[FallbackGuardrailNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_tiered_analysis_notices_from_notice(items: list[FallbackGuardrailNotice]) -> list[TieredAnalysisNotice]:
    out: list[TieredAnalysisNotice] = []
    for item in items:
        derived = new_tiered_analysis_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_tiered_analysis_notice(item: TieredAnalysisNotice) -> str:
    return fallback_guardrail_notice_bucket(item.effective_volume())
