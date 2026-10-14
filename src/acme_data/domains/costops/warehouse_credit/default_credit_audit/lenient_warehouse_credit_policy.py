"""Lenient warehouse credit policies: the record, its validation rules, stores, calculation, views, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.digest.rolling_storage_tier_digest import RollingStorageTierDigest
from acme_data.domains.costops.storage_tier.digest.scheduled_storage_tier_preference import (
    scheduled_storage_tier_preference_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientWarehouseCreditPolicyStatus(StrEnum):
    """Where a lenient warehouse credit policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientWarehouseCreditPolicy:
    """The record of a lenient warehouse credit policy and its current status."""

    code: str
    title: str
    segment: str
    budget: float
    batch_size: int
    bytes_scanned: int
    source: str
    capacity: int
    margin: float
    country: str
    status: LenientWarehouseCreditPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientWarehouseCreditPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientWarehouseCreditPolicyStatus) -> bool:
        match self.status:
            case LenientWarehouseCreditPolicyStatus.IDLE:
                match next_:
                    case LenientWarehouseCreditPolicyStatus.DRAINING:
                        return True
                return False
            case LenientWarehouseCreditPolicyStatus.WARMING:
                return next_ == LenientWarehouseCreditPolicyStatus.DRAINING
            case LenientWarehouseCreditPolicyStatus.READY:
                match next_:
                    case LenientWarehouseCreditPolicyStatus.DRAINING | LenientWarehouseCreditPolicyStatus.STOPPED:
                        return True
                return False
            case LenientWarehouseCreditPolicyStatus.DRAINING:
                return next_ == LenientWarehouseCreditPolicyStatus.STOPPED
        return False

    def move_to(self, next_: LenientWarehouseCreditPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient warehouse credit policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient warehouse credit policy'} {self.code}"

    def projected_total(self) -> float:
        return round(self.budget - float(self.bytes_scanned), 2)

    def copy(self) -> LenientWarehouseCreditPolicy:
        return LenientWarehouseCreditPolicy(
            code=self.code,
            title=self.title,
            segment=self.segment,
            budget=self.budget,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            source=self.source,
            capacity=self.capacity,
            margin=self.margin,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_warehouse_credit_policy(code: str, title: str) -> LenientWarehouseCreditPolicy:
    """Starts a lenient warehouse credit policy in status idle."""
    return LenientWarehouseCreditPolicy(
        code=code,
        title=title,
        segment="",
        budget=0.0,
        batch_size=0,
        bytes_scanned=0,
        source="",
        capacity=0,
        margin=0.0,
        country="",
        status=LenientWarehouseCreditPolicyStatus.IDLE,
    )


class LenientWarehouseCreditPolicyRule(Protocol):
    """A rule a lenient warehouse credit policy must pass. Check returns its problems, or none."""

    def check(self, item: LenientWarehouseCreditPolicy) -> list[str]: ...


@dataclass
class LenientWarehouseCreditPolicySegmentLengthRule:
    max_length: int

    def check(self, item: LenientWarehouseCreditPolicy) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientWarehouseCreditPolicyRequiredSegmentRule:
    message: str

    def check(self, item: LenientWarehouseCreditPolicy) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientWarehouseCreditPolicyTitleLengthRule:
    max_length: int

    def check(self, item: LenientWarehouseCreditPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientWarehouseCreditPolicyValidator:
    """Runs every rule of a lenient warehouse credit policy."""

    rules: list[LenientWarehouseCreditPolicyRule]

    def validate(self, item: LenientWarehouseCreditPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientWarehouseCreditPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientWarehouseCreditPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_warehouse_credit_policy_validator() -> LenientWarehouseCreditPolicyValidator:
    return LenientWarehouseCreditPolicyValidator(
        rules=[LenientWarehouseCreditPolicySegmentLengthRule(max_length=255), LenientWarehouseCreditPolicyRequiredSegmentRule(message="lenient warehouse credit policy needs a value"), LenientWarehouseCreditPolicyTitleLengthRule(max_length=32)],
    )


class LenientWarehouseCreditPolicyStore(Protocol):
    """Keeps lenient warehouse credit policies by code."""

    def find(self, code: str) -> LenientWarehouseCreditPolicy | None: ...

    def save(self, item: LenientWarehouseCreditPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientWarehouseCreditPolicy]: ...


@dataclass
class MemoryLenientWarehouseCreditPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientWarehouseCreditPolicy]
    order: list[str]

    def find(self, code: str) -> LenientWarehouseCreditPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientWarehouseCreditPolicy) -> None:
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

    def list(self) -> list[LenientWarehouseCreditPolicy]:
        out: list[LenientWarehouseCreditPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_warehouse_credit_policy_store() -> LenientWarehouseCreditPolicyStore:
    return MemoryLenientWarehouseCreditPolicyStore(items={}, order=[])


@dataclass
class CachedLenientWarehouseCreditPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientWarehouseCreditPolicyStore
    entries: dict[str, LenientWarehouseCreditPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientWarehouseCreditPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientWarehouseCreditPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientWarehouseCreditPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientWarehouseCreditPolicy]:
        return self.inner.list()


def new_cached_lenient_warehouse_credit_policy_store(
    inner: MemoryLenientWarehouseCreditPolicyStore,
    ttl: int,
    clock: Clock,
) -> LenientWarehouseCreditPolicyStore:
    return CachedLenientWarehouseCreditPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientWarehouseCreditPolicyQuery:
    """Selects lenient warehouse credit policies. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientWarehouseCreditPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientWarehouseCreditPolicy]) -> list[LenientWarehouseCreditPolicy]:
        matched: list[LenientWarehouseCreditPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_warehouse_credit_policies(
    store: LenientWarehouseCreditPolicyStore,
    query: LenientWarehouseCreditPolicyQuery,
) -> list[LenientWarehouseCreditPolicy]:
    return query.apply(store.list())


class LenientWarehouseCreditPolicyAdjuster(Protocol):
    """One step of the lenient warehouse credit policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientWarehouseCreditPolicy, value: float) -> float: ...


@dataclass
class CapLenientWarehouseCreditPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientWarehouseCreditPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientWarehouseCreditPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientWarehouseCreditPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientWarehouseCreditPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientWarehouseCreditPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentLenientWarehouseCreditPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LenientWarehouseCreditPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientWarehouseCreditPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientWarehouseCreditPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientWarehouseCreditPolicyBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: LenientWarehouseCreditPolicy, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class LenientWarehouseCreditPolicyEngine:
    """Runs the lenient warehouse credit policy steps in order and keeps a trace of each."""

    steps: list[LenientWarehouseCreditPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientWarehouseCreditPolicy) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[LenientWarehouseCreditPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_warehouse_credit_policy_engine() -> LenientWarehouseCreditPolicyEngine:
    return LenientWarehouseCreditPolicyEngine(
        steps=[CapLenientWarehouseCreditPolicyAdjuster(cap=21917.0), TieredLenientWarehouseCreditPolicyAdjuster(bounds=[4944.0, 6055.0], rates=[0.94, 1.02]), MinimumLenientWarehouseCreditPolicyAdjuster(minimum=15.6), SegmentLenientWarehouseCreditPolicyAdjuster(factors={"east": 1.14, "retail": 1.38, "central": 0.9}), PercentLenientWarehouseCreditPolicyAdjuster(percent=-0.5), LenientWarehouseCreditPolicyBudgetOffsetAdjuster(weight=1.34)],
        trace=[],
        floor=0.7,
        ceiling=94379.4,
    )


@dataclass
class LenientWarehouseCreditPolicyView:
    """How screens and exports show a lenient warehouse credit policy."""

    code_text: str
    title: str
    segment: str
    budget_text: str
    batch_size_text: str
    bytes_scanned: str
    source_text: str
    capacity: str
    margin_text: str
    country_text: str
    status_label: str


def to_lenient_warehouse_credit_policy_view(item: LenientWarehouseCreditPolicy) -> LenientWarehouseCreditPolicyView:
    return LenientWarehouseCreditPolicyView(
        code_text=item.code,
        title=item.title,
        segment=item.segment,
        budget_text=format(item.budget, ".2f"),
        batch_size_text=str(item.batch_size),
        bytes_scanned=str(item.bytes_scanned),
        source_text=truncate(item.source, 64),
        capacity=str(item.capacity),
        margin_text=format(item.margin, ".2f"),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_warehouse_credit_policy_views(
    items: list[LenientWarehouseCreditPolicy],
) -> list[LenientWarehouseCreditPolicyView]:
    views: list[LenientWarehouseCreditPolicyView] = []
    for item in items:
        views.append(to_lenient_warehouse_credit_policy_view(item))
    return views


def sum_lenient_warehouse_credit_policy_view(view: LenientWarehouseCreditPolicyView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_batch_size = int(view.batch_size_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_budget + float(parsed_batch_size) + float(parsed_bytes_scanned)


def probe_lenient_warehouse_credit_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-warehouse-credit-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_warehouse_credit_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40539.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40539.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_warehouse_credit_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_storage_tier_digests_for_policy(items: list[RollingStorageTierDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_lenient_warehouse_credit_policies_from_digest(
    items: list[RollingStorageTierDigest],
) -> list[LenientWarehouseCreditPolicy]:
    out: list[LenientWarehouseCreditPolicy] = []
    for item in items:
        derived = new_lenient_warehouse_credit_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_lenient_warehouse_credit_policy(item: LenientWarehouseCreditPolicy) -> float:
    return scheduled_storage_tier_preference_weight(9, True)
