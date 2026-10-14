"""Lenient query cost agreements: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientQueryCostAgreementStatus(StrEnum):
    """Where a lenient query cost agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientQueryCostAgreement:
    """A lenient query cost agreement. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    description: str
    amount: float
    starts_at: int
    freshness_hours: int
    row_count: int
    dataset_id: str
    margin: float
    status: LenientQueryCostAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQueryCostAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientQueryCostAgreementStatus) -> bool:
        match self.status:
            case LenientQueryCostAgreementStatus.PROPOSED:
                match next_:
                    case LenientQueryCostAgreementStatus.REJECTED:
                        return True
                return False
            case LenientQueryCostAgreementStatus.APPROVED:
                return next_ == LenientQueryCostAgreementStatus.REJECTED or next_ == LenientQueryCostAgreementStatus.WITHDRAWN
            case LenientQueryCostAgreementStatus.REJECTED:
                return next_ == LenientQueryCostAgreementStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientQueryCostAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient query cost agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(float(self.starts_at) * float(self.freshness_hours), 2)

    def copy(self) -> LenientQueryCostAgreement:
        return LenientQueryCostAgreement(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            description=self.description,
            amount=self.amount,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            row_count=self.row_count,
            dataset_id=self.dataset_id,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_query_cost_agreement(code: str, title: str) -> LenientQueryCostAgreement:
    """Starts a lenient query cost agreement in status proposed."""
    return LenientQueryCostAgreement(
        code=code,
        title=title,
        watermark=0,
        description="",
        amount=0.0,
        starts_at=0,
        freshness_hours=0,
        row_count=0,
        dataset_id="",
        margin=0.0,
        status=LenientQueryCostAgreementStatus.PROPOSED,
    )


class LenientQueryCostAgreementStore(Protocol):
    """Keeps lenient query cost agreements by code."""

    def find(self, code: str) -> LenientQueryCostAgreement | None: ...

    def save(self, item: LenientQueryCostAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientQueryCostAgreement]: ...


@dataclass
class MemoryLenientQueryCostAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientQueryCostAgreement]
    order: list[str]

    def find(self, code: str) -> LenientQueryCostAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientQueryCostAgreement) -> None:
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

    def list(self) -> list[LenientQueryCostAgreement]:
        out: list[LenientQueryCostAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_query_cost_agreement_store() -> LenientQueryCostAgreementStore:
    return MemoryLenientQueryCostAgreementStore(items={}, order=[])


@dataclass
class CachedLenientQueryCostAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientQueryCostAgreementStore
    entries: dict[str, LenientQueryCostAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientQueryCostAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientQueryCostAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientQueryCostAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientQueryCostAgreement]:
        return self.inner.list()


def new_cached_lenient_query_cost_agreement_store(
    inner: MemoryLenientQueryCostAgreementStore,
    ttl: int,
    clock: Clock,
) -> LenientQueryCostAgreementStore:
    return CachedLenientQueryCostAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientQueryCostAgreementQuery:
    """Selects lenient query cost agreements. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientQueryCostAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientQueryCostAgreement]) -> list[LenientQueryCostAgreement]:
        matched: list[LenientQueryCostAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_query_cost_agreements(
    store: LenientQueryCostAgreementStore,
    query: LenientQueryCostAgreementQuery,
) -> list[LenientQueryCostAgreement]:
    return query.apply(store.list())


class LenientQueryCostAgreementStep(Protocol):
    """One step of the lenient query cost agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientQueryCostAgreement, value: float) -> float: ...


@dataclass
class CapLenientQueryCostAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientQueryCostAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientQueryCostAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientQueryCostAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientQueryCostAgreementFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: LenientQueryCostAgreement, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class LenientQueryCostAgreementEngine:
    """Runs the lenient query cost agreement steps in order and keeps a trace of each."""

    steps: list[LenientQueryCostAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientQueryCostAgreement) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[LenientQueryCostAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_query_cost_agreement_engine(flags: Registry) -> LenientQueryCostAgreementEngine:
    return LenientQueryCostAgreementEngine(
        steps=[CapLenientQueryCostAgreementAdjuster(cap=33896.0), FlaggedLenientQueryCostAgreementAdjuster(flags=flags, flag="lenient-query-cost-agreement-seasonal", percent=-8.3), LenientQueryCostAgreementFreshnessHoursOffsetAdjuster(weight=0.23)],
        trace=[],
        floor=3.1,
        ceiling=97310.1,
    )


@dataclass
class LenientQueryCostAgreementView:
    """How screens and exports show a lenient query cost agreement."""

    code_text: str
    title: str
    watermark: str
    description: str
    amount: str
    starts_at_text: str
    freshness_hours_text: str
    row_count: str
    dataset_id: str
    margin: str
    status_label: str


def to_lenient_query_cost_agreement_view(item: LenientQueryCostAgreement) -> LenientQueryCostAgreementView:
    return LenientQueryCostAgreementView(
        code_text=truncate(item.code, 80),
        title=truncate(item.title, 120),
        watermark=str(item.watermark),
        description=item.description,
        amount=format(item.amount, ".2f"),
        starts_at_text=str(item.starts_at),
        freshness_hours_text=str(item.freshness_hours),
        row_count=str(item.row_count),
        dataset_id=truncate(item.dataset_id, 80),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_query_cost_agreement_views(
    items: list[LenientQueryCostAgreement],
) -> list[LenientQueryCostAgreementView]:
    views: list[LenientQueryCostAgreementView] = []
    for item in items:
        views.append(to_lenient_query_cost_agreement_view(item))
    return views


def sum_lenient_query_cost_agreement_view(view: LenientQueryCostAgreementView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_amount = float(view.amount)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_watermark) + parsed_amount + float(parsed_starts_at)


def probe_lenient_query_cost_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-query-cost-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_query_cost_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
