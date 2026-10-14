"""Idle cluster rollups: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.pending_cost_allocation.regional_query_cost_allocation import (
    normalize_regional_query_cost_allocation_code,
)
from acme_data.domains.costops.query_cost.pending_cost_allocation.rolling_query_cost_agreement import (
    RollingQueryCostAgreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IdleClusterRollupStatus(StrEnum):
    """Where a idle cluster rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterRollup:
    """The record of a idle cluster rollup and its current status."""

    code: str
    label: str
    created_at: int
    schema_version: int
    reviewer: str
    maximum: float
    ends_at: int
    status: IdleClusterRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterRollupStatus) -> bool:
        match self.status:
            case IdleClusterRollupStatus.DRAFT:
                return next_ == IdleClusterRollupStatus.PENDING or next_ == IdleClusterRollupStatus.CLOSED
            case IdleClusterRollupStatus.PENDING:
                return next_ == IdleClusterRollupStatus.CLOSED
            case IdleClusterRollupStatus.ACTIVE:
                match next_:
                    case IdleClusterRollupStatus.SUSPENDED | IdleClusterRollupStatus.CLOSED:
                        return True
                return False
            case IdleClusterRollupStatus.SUSPENDED:
                match next_:
                    case IdleClusterRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'idle cluster rollup'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.created_at) + float(self.ends_at), 2)

    def copy(self) -> IdleClusterRollup:
        return IdleClusterRollup(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            schema_version=self.schema_version,
            reviewer=self.reviewer,
            maximum=self.maximum,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_rollup(code: str, label: str) -> IdleClusterRollup:
    """Starts a idle cluster rollup in status draft."""
    return IdleClusterRollup(
        code=code,
        label=label,
        created_at=0,
        schema_version=0,
        reviewer="",
        maximum=0.0,
        ends_at=0,
        status=IdleClusterRollupStatus.DRAFT,
    )


class IdleClusterRollupRule(Protocol):
    """A rule a idle cluster rollup must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterRollup) -> list[str]: ...


@dataclass
class IdleClusterRollupCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterRollupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterRollup) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterRollupLabelLengthRule:
    max_length: int

    def check(self, item: IdleClusterRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterRollupRequiredReviewerRule:
    message: str

    def check(self, item: IdleClusterRollup) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterRollupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: IdleClusterRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class IdleClusterRollupValidator:
    """Runs every rule of a idle cluster rollup."""

    rules: list[IdleClusterRollupRule]

    def validate(self, item: IdleClusterRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_rollup_validator() -> IdleClusterRollupValidator:
    return IdleClusterRollupValidator(
        rules=[IdleClusterRollupCodeLengthRule(max_length=3600), IdleClusterRollupEndsAtRangeRule(min=255, max=1000), IdleClusterRollupLabelLengthRule(max_length=3600), IdleClusterRollupRequiredReviewerRule(message="idle cluster rollup needs a value"), IdleClusterRollupAllowedLabelRule(allowed=["fallback"])],
    )


class IdleClusterRollupStore(Protocol):
    """Keeps idle cluster rollups by code."""

    def find(self, code: str) -> IdleClusterRollup | None: ...

    def save(self, item: IdleClusterRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterRollup]: ...


@dataclass
class MemoryIdleClusterRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterRollup]
    order: list[str]

    def find(self, code: str) -> IdleClusterRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterRollup) -> None:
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

    def list(self) -> list[IdleClusterRollup]:
        out: list[IdleClusterRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_rollup_store() -> IdleClusterRollupStore:
    return MemoryIdleClusterRollupStore(items={}, order=[])


@dataclass
class CachedIdleClusterRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterRollupStore
    entries: dict[str, IdleClusterRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterRollup]:
        return self.inner.list()


def new_cached_idle_cluster_rollup_store(
    inner: MemoryIdleClusterRollupStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterRollupStore:
    return CachedIdleClusterRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterRollupQuery:
    """Selects idle cluster rollups. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterRollup]) -> list[IdleClusterRollup]:
        matched: list[IdleClusterRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_rollups(
    store: IdleClusterRollupStore,
    query: IdleClusterRollupQuery,
) -> list[IdleClusterRollup]:
    return query.apply(store.list())


class IdleClusterRollupStep(Protocol):
    """One step of the idle cluster rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterRollup, value: float) -> float: ...


@dataclass
class MinimumIdleClusterRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingIdleClusterRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IdleClusterRollupCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: IdleClusterRollup, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class TieredIdleClusterRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterRollupEngine:
    """Runs the idle cluster rollup steps in order and keeps a trace of each."""

    steps: list[IdleClusterRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IdleClusterRollup) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_idle_cluster_rollup_engine() -> IdleClusterRollupEngine:
    return IdleClusterRollupEngine(
        steps=[MinimumIdleClusterRollupAdjuster(minimum=11.0), RoundingIdleClusterRollupAdjuster(step=5.0), IdleClusterRollupCreatedAtOffsetAdjuster(weight=1.5), TieredIdleClusterRollupAdjuster(bounds=[476.0, 2705.0, 7824.0, 9747.0], rates=[1.13, 0.92, 1.1, 0.94])],
        trace=[],
        floor=1.3,
        ceiling=72795.4,
    )


@dataclass
class IdleClusterRollupView:
    """How screens and exports show a idle cluster rollup."""

    code: str
    label_text: str
    created_at_text: str
    schema_version_text: str
    reviewer_text: str
    maximum: str
    ends_at: str
    status_label: str


def to_idle_cluster_rollup_view(item: IdleClusterRollup) -> IdleClusterRollupView:
    return IdleClusterRollupView(
        code=item.code,
        label_text=item.label,
        created_at_text=str(item.created_at),
        schema_version_text=str(item.schema_version),
        reviewer_text=item.reviewer,
        maximum=format(item.maximum, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_rollup_views(items: list[IdleClusterRollup]) -> list[IdleClusterRollupView]:
    views: list[IdleClusterRollupView] = []
    for item in items:
        views.append(to_idle_cluster_rollup_view(item))
    return views


def sum_idle_cluster_rollup_view(view: IdleClusterRollupView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_schema_version = int(view.schema_version_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_created_at) + float(parsed_schema_version) + parsed_maximum


def idle_cluster_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def idle_cluster_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_idle_cluster_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_idle_cluster_rollup_code(code: str) -> str:
    """Puts a idle cluster rollup code in its canonical ICR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICR-"):
        return clean
    return f"ICR-{clean.replace(' ', '-')}"


def summarize_rolling_query_cost_agreements_for_rollup(items: list[RollingQueryCostAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_idle_cluster_rollups_from_agreement(items: list[RollingQueryCostAgreement]) -> list[IdleClusterRollup]:
    out: list[IdleClusterRollup] = []
    for item in items:
        derived = new_idle_cluster_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_idle_cluster_rollup(item: IdleClusterRollup) -> str:
    return normalize_regional_query_cost_allocation_code(item.code)
