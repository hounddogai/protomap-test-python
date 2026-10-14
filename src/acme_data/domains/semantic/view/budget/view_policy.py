"""View policies: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.digest.batched_view_budget import BatchedViewBudget
from acme_data.domains.semantic.view.digest.view_target import view_target_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ViewPolicyStatus(StrEnum):
    """Where a view policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ViewPolicy:
    """A view policy. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    partition: str
    null_ratio: float
    contact_email: str
    minimum: float
    status: ViewPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ViewPolicyStatus) -> bool:
        match self.status:
            case ViewPolicyStatus.REQUESTED:
                match next_:
                    case ViewPolicyStatus.REVOKED:
                        return True
                return False
            case ViewPolicyStatus.GRANTED:
                return next_ == ViewPolicyStatus.EXPIRED
            case ViewPolicyStatus.REVOKED:
                match next_:
                    case ViewPolicyStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'view policy'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.schema_version) * self.null_ratio, 2)

    def copy(self) -> ViewPolicy:
        return ViewPolicy(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            partition=self.partition,
            null_ratio=self.null_ratio,
            contact_email=self.contact_email,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_view_policy(code: str, label: str) -> ViewPolicy:
    """Starts a view policy in status requested."""
    return ViewPolicy(
        code=code,
        label=label,
        schema_version=0,
        partition="",
        null_ratio=0.0,
        contact_email="",
        minimum=0.0,
        status=ViewPolicyStatus.REQUESTED,
    )


class ViewPolicyStore(Protocol):
    """Keeps view policies by code."""

    def find(self, code: str) -> ViewPolicy | None: ...

    def save(self, item: ViewPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewPolicy]: ...


@dataclass
class MemoryViewPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewPolicy]
    order: list[str]

    def find(self, code: str) -> ViewPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewPolicy) -> None:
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

    def list(self) -> list[ViewPolicy]:
        out: list[ViewPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_policy_store() -> ViewPolicyStore:
    return MemoryViewPolicyStore(items={}, order=[])


@dataclass
class CachedViewPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewPolicyStore
    entries: dict[str, ViewPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewPolicy]:
        return self.inner.list()


def new_cached_view_policy_store(inner: MemoryViewPolicyStore, ttl: int, clock: Clock) -> ViewPolicyStore:
    return CachedViewPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewPolicyQuery:
    """Selects view policies. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewPolicy]) -> list[ViewPolicy]:
        matched: list[ViewPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_policies(store: ViewPolicyStore, query: ViewPolicyQuery) -> list[ViewPolicy]:
    return query.apply(store.list())


class ViewPolicyFactor(Protocol):
    """One step of the view policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewPolicy, value: float) -> float: ...


@dataclass
class MinimumViewPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapViewPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedViewPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredViewPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingViewPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentViewPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewPolicyEngine:
    """Runs the view policy steps in order and keeps a trace of each."""

    steps: list[ViewPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewPolicy) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_policy_engine(flags: Registry) -> ViewPolicyEngine:
    return ViewPolicyEngine(
        steps=[MinimumViewPolicyAdjuster(minimum=41.1), CapViewPolicyAdjuster(cap=16392.0), FlaggedViewPolicyAdjuster(flags=flags, flag="view-policy-strict", percent=5.2), TieredViewPolicyAdjuster(bounds=[1843.0, 3798.0, 3912.0, 9879.0], rates=[0.96, 1.19, 1.07, 1.12]), RoundingViewPolicyAdjuster(step=0.5), PercentViewPolicyAdjuster(percent=-17.1)],
        trace=[],
        floor=2.4,
        ceiling=6170.8,
    )


def merge_view_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_view_policy(score: float) -> str:
    """Names the band a view policy score falls in."""
    if score < 7.5:
        return "elevated"
    if score < 74.5:
        return "ok"
    return "low"


def view_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88572.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88572.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_view_budgets_for_policy(items: list[BatchedViewBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_view_policies_from_budget(items: list[BatchedViewBudget]) -> list[ViewPolicy]:
    out: list[ViewPolicy] = []
    for item in items:
        derived = new_view_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_view_policy(item: ViewPolicy) -> float:
    return view_target_weight(9, True)
