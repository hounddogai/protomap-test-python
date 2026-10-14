"""Tiered throttle policies: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.review.primary_cursor_quota import (
    PrimaryCursorQuota,
    normalize_primary_cursor_quota_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredThrottlePolicyStatus(StrEnum):
    """Where a tiered throttle policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredThrottlePolicy:
    """One tiered throttle policy, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    notes: str
    limit: int
    updated_at: int
    status: TieredThrottlePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredThrottlePolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredThrottlePolicyStatus) -> bool:
        match self.status:
            case TieredThrottlePolicyStatus.PLANNED:
                match next_:
                    case TieredThrottlePolicyStatus.CANCELLED:
                        return True
                return False
            case TieredThrottlePolicyStatus.SCHEDULED:
                return next_ == TieredThrottlePolicyStatus.IN_PROGRESS
            case TieredThrottlePolicyStatus.IN_PROGRESS:
                return next_ == TieredThrottlePolicyStatus.COMPLETED or next_ == TieredThrottlePolicyStatus.CANCELLED
            case TieredThrottlePolicyStatus.COMPLETED:
                match next_:
                    case TieredThrottlePolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredThrottlePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered throttle policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered throttle policy'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) - float(self.freshness_hours), 2)

    def copy(self) -> TieredThrottlePolicy:
        return TieredThrottlePolicy(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            limit=self.limit,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_throttle_policy(code: str, label: str) -> TieredThrottlePolicy:
    """Starts a tiered throttle policy in status planned."""
    return TieredThrottlePolicy(
        code=code,
        label=label,
        freshness_hours=0,
        notes="",
        limit=0,
        updated_at=0,
        status=TieredThrottlePolicyStatus.PLANNED,
    )


class TieredThrottlePolicyRule(Protocol):
    """A rule a tiered throttle policy must pass. Check returns its problems, or none."""

    def check(self, item: TieredThrottlePolicy) -> list[str]: ...


@dataclass
class TieredThrottlePolicyCodeLengthRule:
    max_length: int

    def check(self, item: TieredThrottlePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredThrottlePolicyRequiredNotesRule:
    message: str

    def check(self, item: TieredThrottlePolicy) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredThrottlePolicyUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredThrottlePolicy) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class TieredThrottlePolicyAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TieredThrottlePolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class TieredThrottlePolicyValidator:
    """Runs every rule of a tiered throttle policy."""

    rules: list[TieredThrottlePolicyRule]

    def validate(self, item: TieredThrottlePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredThrottlePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredThrottlePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_throttle_policy_validator() -> TieredThrottlePolicyValidator:
    return TieredThrottlePolicyValidator(
        rules=[TieredThrottlePolicyCodeLengthRule(max_length=80), TieredThrottlePolicyRequiredNotesRule(message="tiered throttle policy needs this field"), TieredThrottlePolicyUpdatedAtRangeRule(min=80, max=1000), TieredThrottlePolicyAllowedLabelRule(allowed=["seasonal", "batched"])],
    )


class TieredThrottlePolicyStore(Protocol):
    """Keeps tiered throttle policies by code."""

    def find(self, code: str) -> TieredThrottlePolicy | None: ...

    def save(self, item: TieredThrottlePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredThrottlePolicy]: ...


@dataclass
class MemoryTieredThrottlePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredThrottlePolicy]
    order: list[str]

    def find(self, code: str) -> TieredThrottlePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredThrottlePolicy) -> None:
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

    def list(self) -> list[TieredThrottlePolicy]:
        out: list[TieredThrottlePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_throttle_policy_store() -> TieredThrottlePolicyStore:
    return MemoryTieredThrottlePolicyStore(items={}, order=[])


@dataclass
class CachedTieredThrottlePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredThrottlePolicyStore
    entries: dict[str, TieredThrottlePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredThrottlePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredThrottlePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredThrottlePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredThrottlePolicy]:
        return self.inner.list()


def new_cached_tiered_throttle_policy_store(
    inner: MemoryTieredThrottlePolicyStore,
    ttl: int,
    clock: Clock,
) -> TieredThrottlePolicyStore:
    return CachedTieredThrottlePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredThrottlePolicyQuery:
    """Selects tiered throttle policies. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredThrottlePolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredThrottlePolicy]) -> list[TieredThrottlePolicy]:
        matched: list[TieredThrottlePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_throttle_policies(
    store: TieredThrottlePolicyStore,
    query: TieredThrottlePolicyQuery,
) -> list[TieredThrottlePolicy]:
    return query.apply(store.list())


class TieredThrottlePolicyFactor(Protocol):
    """One step of the tiered throttle policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredThrottlePolicy, value: float) -> float: ...


@dataclass
class TieredTieredThrottlePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredThrottlePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredThrottlePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredThrottlePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredThrottlePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredThrottlePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelTieredThrottlePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredThrottlePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredThrottlePolicyEngine:
    """Runs the tiered throttle policy steps in order and keeps a trace of each."""

    steps: list[TieredThrottlePolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredThrottlePolicy) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[TieredThrottlePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_throttle_policy_engine() -> TieredThrottlePolicyEngine:
    return TieredThrottlePolicyEngine(
        steps=[TieredTieredThrottlePolicyAdjuster(bounds=[3980.0, 4372.0, 8497.0], rates=[1.0, 0.89, 0.82]), CapTieredThrottlePolicyAdjuster(cap=8423.0), MinimumTieredThrottlePolicyAdjuster(minimum=5.0), LabelTieredThrottlePolicyAdjuster(factors={"north": 1.27, "south": 1.32, "online": 1.09})],
        trace=[],
        floor=2.8,
        ceiling=37808.6,
    )


@dataclass
class TieredThrottlePolicyManager:
    """Moves tiered throttle policies through their life cycle and keeps a journal of what it did."""

    store: TieredThrottlePolicyStore
    validator: TieredThrottlePolicyValidator
    clock: Clock
    journal: list[str]
    engine: TieredThrottlePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered throttle policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredThrottlePolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered throttle policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredThrottlePolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered throttle policy {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_throttle_policy_manager(
    store: TieredThrottlePolicyStore,
    clock: Clock,
) -> TieredThrottlePolicyManager:
    return TieredThrottlePolicyManager(
        store=store,
        validator=default_tiered_throttle_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_throttle_policy_engine(),
    )


def tiered_throttle_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tiered_throttle_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_primary_cursor_quotas_for_policy(items: list[PrimaryCursorQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_throttle_policies_from_quota(items: list[PrimaryCursorQuota]) -> list[TieredThrottlePolicy]:
    out: list[TieredThrottlePolicy] = []
    for item in items:
        derived = new_tiered_throttle_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_tiered_throttle_policy(item: TieredThrottlePolicy) -> str:
    return normalize_primary_cursor_quota_code(item.code)
