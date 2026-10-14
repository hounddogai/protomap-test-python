"""Strict guardrail plans: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.metric.variant_metric import (
    VariantMetric,
    normalize_variant_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictGuardrailPlanStatus(StrEnum):
    """Where a strict guardrail plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictGuardrailPlan:
    """One strict guardrail plan, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    margin: float
    threshold: float
    active: bool
    status: StrictGuardrailPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGuardrailPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictGuardrailPlanStatus) -> bool:
        match self.status:
            case StrictGuardrailPlanStatus.PROPOSED:
                match next_:
                    case StrictGuardrailPlanStatus.APPROVED | StrictGuardrailPlanStatus.REJECTED:
                        return True
                return False
            case StrictGuardrailPlanStatus.APPROVED:
                match next_:
                    case StrictGuardrailPlanStatus.WITHDRAWN:
                        return True
                return False
            case StrictGuardrailPlanStatus.REJECTED:
                match next_:
                    case StrictGuardrailPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictGuardrailPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict guardrail plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict guardrail plan'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.margin - self.threshold, 2)

    def copy(self) -> StrictGuardrailPlan:
        return StrictGuardrailPlan(
            code=self.code,
            label=self.label,
            channel=self.channel,
            margin=self.margin,
            threshold=self.threshold,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_guardrail_plan(code: str, label: str) -> StrictGuardrailPlan:
    """Starts a strict guardrail plan in status proposed."""
    return StrictGuardrailPlan(
        code=code,
        label=label,
        channel="",
        margin=0.0,
        threshold=0.0,
        active=False,
        status=StrictGuardrailPlanStatus.PROPOSED,
    )


class StrictGuardrailPlanStore(Protocol):
    """Keeps strict guardrail plans by code."""

    def find(self, code: str) -> StrictGuardrailPlan | None: ...

    def save(self, item: StrictGuardrailPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictGuardrailPlan]: ...


@dataclass
class MemoryStrictGuardrailPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictGuardrailPlan]
    order: list[str]

    def find(self, code: str) -> StrictGuardrailPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictGuardrailPlan) -> None:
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

    def list(self) -> list[StrictGuardrailPlan]:
        out: list[StrictGuardrailPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_guardrail_plan_store() -> StrictGuardrailPlanStore:
    return MemoryStrictGuardrailPlanStore(items={}, order=[])


@dataclass
class CachedStrictGuardrailPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictGuardrailPlanStore
    entries: dict[str, StrictGuardrailPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictGuardrailPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictGuardrailPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictGuardrailPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictGuardrailPlan]:
        return self.inner.list()


def new_cached_strict_guardrail_plan_store(
    inner: MemoryStrictGuardrailPlanStore,
    ttl: int,
    clock: Clock,
) -> StrictGuardrailPlanStore:
    return CachedStrictGuardrailPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictGuardrailPlanQuery:
    """Selects strict guardrail plans. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictGuardrailPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictGuardrailPlan]) -> list[StrictGuardrailPlan]:
        matched: list[StrictGuardrailPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_guardrail_plans(
    store: StrictGuardrailPlanStore,
    query: StrictGuardrailPlanQuery,
) -> list[StrictGuardrailPlan]:
    return query.apply(store.list())


class StrictGuardrailPlanModifier(Protocol):
    """One step of the strict guardrail plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictGuardrailPlan, value: float) -> float: ...


@dataclass
class MinimumStrictGuardrailPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictGuardrailPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelStrictGuardrailPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: StrictGuardrailPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictGuardrailPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictGuardrailPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictGuardrailPlanEngine:
    """Runs the strict guardrail plan steps in order and keeps a trace of each."""

    steps: list[StrictGuardrailPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictGuardrailPlan) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictGuardrailPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_guardrail_plan_engine() -> StrictGuardrailPlanEngine:
    return StrictGuardrailPlanEngine(
        steps=[MinimumStrictGuardrailPlanAdjuster(minimum=37.6), ChannelStrictGuardrailPlanAdjuster(factors={"west": 0.93, "retail": 1.34, "central": 0.97}), PercentStrictGuardrailPlanAdjuster(percent=-2.1)],
        trace=[],
        floor=4.4,
        ceiling=67924.6,
    )


def strict_guardrail_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_strict_guardrail_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-guardrail-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_variant_metrics_for_plan(items: list[VariantMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_strict_guardrail_plans_from_metric(items: list[VariantMetric]) -> list[StrictGuardrailPlan]:
    out: list[StrictGuardrailPlan] = []
    for item in items:
        derived = new_strict_guardrail_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_strict_guardrail_plan(item: StrictGuardrailPlan) -> str:
    return normalize_variant_metric_code(item.code)
