"""Partition plan claims: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PartitionPlanClaimStatus(StrEnum):
    """Where a partition plan claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PartitionPlanClaim:
    """The record of a partition plan claim and its current status."""

    code: str
    label: str
    segment: str
    cost: float
    amount: float
    feature_name: str
    accuracy: float
    archived: bool
    priority: int
    created_at: int
    status: PartitionPlanClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanClaimStatus) -> bool:
        match self.status:
            case PartitionPlanClaimStatus.DRAFT:
                return next_ == PartitionPlanClaimStatus.PENDING or next_ == PartitionPlanClaimStatus.CLOSED
            case PartitionPlanClaimStatus.PENDING:
                return next_ == PartitionPlanClaimStatus.SUSPENDED
            case PartitionPlanClaimStatus.ACTIVE:
                return next_ == PartitionPlanClaimStatus.SUSPENDED or next_ == PartitionPlanClaimStatus.CLOSED
            case PartitionPlanClaimStatus.SUSPENDED:
                return next_ == PartitionPlanClaimStatus.CLOSED
        return False

    def move_to(self, next_: PartitionPlanClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.created_at) * self.cost, 2)

    def copy(self) -> PartitionPlanClaim:
        return PartitionPlanClaim(
            code=self.code,
            label=self.label,
            segment=self.segment,
            cost=self.cost,
            amount=self.amount,
            feature_name=self.feature_name,
            accuracy=self.accuracy,
            archived=self.archived,
            priority=self.priority,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_partition_plan_claim(code: str, label: str) -> PartitionPlanClaim:
    """Starts a partition plan claim in status draft."""
    return PartitionPlanClaim(
        code=code,
        label=label,
        segment="",
        cost=0.0,
        amount=0.0,
        feature_name="",
        accuracy=0.0,
        archived=False,
        priority=0,
        created_at=0,
        status=PartitionPlanClaimStatus.DRAFT,
    )


class PartitionPlanClaimRule(Protocol):
    """A rule a partition plan claim must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanClaim) -> list[str]: ...


@dataclass
class PartitionPlanClaimSegmentLengthRule:
    max_length: int

    def check(self, item: PartitionPlanClaim) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanClaimCostRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanClaim) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanClaimCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanClaimArchivedGuardRule:
    limit: float

    def check(self, item: PartitionPlanClaim) -> list[str]:
        if item.archived and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while archived"]
        return []


@dataclass
class PartitionPlanClaimAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanClaim) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanClaimValidator:
    """Runs every rule of a partition plan claim."""

    rules: list[PartitionPlanClaimRule]

    def validate(self, item: PartitionPlanClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_claim_validator() -> PartitionPlanClaimValidator:
    return PartitionPlanClaimValidator(
        rules=[PartitionPlanClaimSegmentLengthRule(max_length=32), PartitionPlanClaimCostRangeRule(min=7.6, max=390.4), PartitionPlanClaimCodePrefixRule(prefix="ACM"), PartitionPlanClaimArchivedGuardRule(limit=4.3), PartitionPlanClaimAccuracyRangeRule(min=8.8, max=2829.6)],
    )


class PartitionPlanClaimStore(Protocol):
    """Keeps partition plan claims by code."""

    def find(self, code: str) -> PartitionPlanClaim | None: ...

    def save(self, item: PartitionPlanClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanClaim]: ...


@dataclass
class MemoryPartitionPlanClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanClaim]
    order: list[str]

    def find(self, code: str) -> PartitionPlanClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanClaim) -> None:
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

    def list(self) -> list[PartitionPlanClaim]:
        out: list[PartitionPlanClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_claim_store() -> PartitionPlanClaimStore:
    return MemoryPartitionPlanClaimStore(items={}, order=[])


@dataclass
class CachedPartitionPlanClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanClaimStore
    entries: dict[str, PartitionPlanClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanClaim]:
        return self.inner.list()


def new_cached_partition_plan_claim_store(
    inner: MemoryPartitionPlanClaimStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanClaimStore:
    return CachedPartitionPlanClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanClaimQuery:
    """Selects partition plan claims. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanClaim]) -> list[PartitionPlanClaim]:
        matched: list[PartitionPlanClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_claims(
    store: PartitionPlanClaimStore,
    query: PartitionPlanClaimQuery,
) -> list[PartitionPlanClaim]:
    return query.apply(store.list())


class PartitionPlanClaimAdjuster(Protocol):
    """One step of the partition plan claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanClaim, value: float) -> float: ...


@dataclass
class SegmentPartitionPlanClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PartitionPlanClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPartitionPlanClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPartitionPlanClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPartitionPlanClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPartitionPlanClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PartitionPlanClaimEngine:
    """Runs the partition plan claim steps in order and keeps a trace of each."""

    steps: list[PartitionPlanClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanClaim) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[PartitionPlanClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_claim_engine(flags: Registry) -> PartitionPlanClaimEngine:
    return PartitionPlanClaimEngine(
        steps=[SegmentPartitionPlanClaimAdjuster(factors={"north": 0.91, "west": 1.19, "central": 1.19}), PercentPartitionPlanClaimAdjuster(percent=-3.2), FlaggedPartitionPlanClaimAdjuster(flags=flags, flag="partition-plan-claim-strict", percent=-5.8), MinimumPartitionPlanClaimAdjuster(minimum=12.3), RoundingPartitionPlanClaimAdjuster(step=0.05)],
        trace=[],
        floor=3.1,
        ceiling=36432.9,
    )


@dataclass
class PartitionPlanClaimCoordinator:
    """Moves partition plan claims through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanClaimStore
    validator: PartitionPlanClaimValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_partition_plan_claim_coordinator(
    store: PartitionPlanClaimStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanClaimCoordinator:
    return PartitionPlanClaimCoordinator(
        store=store,
        validator=default_partition_plan_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_claim_engine(flags),
    )


def partition_plan_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_partition_plan_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_partition_plan_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
