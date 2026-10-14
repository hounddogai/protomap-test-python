"""Partition plan allocations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PartitionPlanAllocationStatus(StrEnum):
    """Where a partition plan allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PartitionPlanAllocation:
    """The record of a partition plan allocation and its current status."""

    code: str
    title: str
    schema_version: int
    grace_days: int
    updated_at: int
    phone: str
    currency: str
    minimum: float
    priority: int
    name: str
    batch_size: int
    status: PartitionPlanAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanAllocationStatus) -> bool:
        match self.status:
            case PartitionPlanAllocationStatus.IDLE:
                match next_:
                    case PartitionPlanAllocationStatus.WARMING:
                        return True
                return False
            case PartitionPlanAllocationStatus.WARMING:
                return next_ == PartitionPlanAllocationStatus.STOPPED
            case PartitionPlanAllocationStatus.READY:
                return next_ == PartitionPlanAllocationStatus.DRAINING
            case PartitionPlanAllocationStatus.DRAINING:
                match next_:
                    case PartitionPlanAllocationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'partition plan allocation'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.schema_version) + float(self.grace_days), 2)

    def copy(self) -> PartitionPlanAllocation:
        return PartitionPlanAllocation(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            grace_days=self.grace_days,
            updated_at=self.updated_at,
            phone=self.phone,
            currency=self.currency,
            minimum=self.minimum,
            priority=self.priority,
            name=self.name,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_allocation(code: str, title: str) -> PartitionPlanAllocation:
    """Starts a partition plan allocation in status idle."""
    return PartitionPlanAllocation(
        code=code,
        title=title,
        schema_version=0,
        grace_days=0,
        updated_at=0,
        phone="",
        currency="",
        minimum=0.0,
        priority=0,
        name="",
        batch_size=0,
        status=PartitionPlanAllocationStatus.IDLE,
    )


class PartitionPlanAllocationRule(Protocol):
    """A rule a partition plan allocation must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanAllocation) -> list[str]: ...


@dataclass
class PartitionPlanAllocationUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanAllocation) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanAllocationRequiredPhoneRule:
    message: str

    def check(self, item: PartitionPlanAllocation) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanAllocationCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanAllocationTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanAllocationValidator:
    """Runs every rule of a partition plan allocation."""

    rules: list[PartitionPlanAllocationRule]

    def validate(self, item: PartitionPlanAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_allocation_validator() -> PartitionPlanAllocationValidator:
    return PartitionPlanAllocationValidator(
        rules=[PartitionPlanAllocationUpdatedAtRangeRule(min=120, max=1000), PartitionPlanAllocationRequiredPhoneRule(message="partition plan allocation needs this field"), PartitionPlanAllocationCodePrefixRule(prefix="ACM"), PartitionPlanAllocationTitleLengthRule(max_length=1000)],
    )


class PartitionPlanAllocationStore(Protocol):
    """Keeps partition plan allocations by code."""

    def find(self, code: str) -> PartitionPlanAllocation | None: ...

    def save(self, item: PartitionPlanAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanAllocation]: ...


@dataclass
class MemoryPartitionPlanAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanAllocation]
    order: list[str]

    def find(self, code: str) -> PartitionPlanAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanAllocation) -> None:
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

    def list(self) -> list[PartitionPlanAllocation]:
        out: list[PartitionPlanAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_allocation_store() -> PartitionPlanAllocationStore:
    return MemoryPartitionPlanAllocationStore(items={}, order=[])


@dataclass
class CachedPartitionPlanAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanAllocationStore
    entries: dict[str, PartitionPlanAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanAllocation]:
        return self.inner.list()


def new_cached_partition_plan_allocation_store(
    inner: MemoryPartitionPlanAllocationStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanAllocationStore:
    return CachedPartitionPlanAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanAllocationQuery:
    """Selects partition plan allocations. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanAllocation]) -> list[PartitionPlanAllocation]:
        matched: list[PartitionPlanAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_allocations(
    store: PartitionPlanAllocationStore,
    query: PartitionPlanAllocationQuery,
) -> list[PartitionPlanAllocation]:
    return query.apply(store.list())


class PartitionPlanAllocationStep(Protocol):
    """One step of the partition plan allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanAllocation, value: float) -> float: ...


@dataclass
class FlaggedPartitionPlanAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanAllocationGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: PartitionPlanAllocation, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PercentPartitionPlanAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPartitionPlanAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPartitionPlanAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitlePartitionPlanAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PartitionPlanAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanAllocationEngine:
    """Runs the partition plan allocation steps in order and keeps a trace of each."""

    steps: list[PartitionPlanAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanAllocation) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PartitionPlanAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_allocation_engine(flags: Registry) -> PartitionPlanAllocationEngine:
    return PartitionPlanAllocationEngine(
        steps=[FlaggedPartitionPlanAllocationAdjuster(flags=flags, flag="partition-plan-allocation-manual", percent=-5.0), PartitionPlanAllocationGraceDaysOffsetAdjuster(weight=0.69), PercentPartitionPlanAllocationAdjuster(percent=-15.2), MinimumPartitionPlanAllocationAdjuster(minimum=3.6), RoundingPartitionPlanAllocationAdjuster(step=0.1), TitlePartitionPlanAllocationAdjuster(factors={"retail": 0.82})],
        trace=[],
        floor=0.5,
        ceiling=21153.8,
    )


@dataclass
class PartitionPlanAllocationView:
    """How screens and exports show a partition plan allocation."""

    code: str
    title_text: str
    schema_version: str
    grace_days: str
    updated_at_text: str
    phone_text: str
    currency: str
    minimum: str
    priority: str
    name_text: str
    batch_size: str
    status_label: str


def to_partition_plan_allocation_view(item: PartitionPlanAllocation) -> PartitionPlanAllocationView:
    return PartitionPlanAllocationView(
        code=item.code,
        title_text=item.title,
        schema_version=str(item.schema_version),
        grace_days=str(item.grace_days),
        updated_at_text=str(item.updated_at),
        phone_text=item.phone,
        currency=item.currency,
        minimum=format(item.minimum, ".2f"),
        priority=str(item.priority),
        name_text=item.name,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_allocation_views(items: list[PartitionPlanAllocation]) -> list[PartitionPlanAllocationView]:
    views: list[PartitionPlanAllocationView] = []
    for item in items:
        views.append(to_partition_plan_allocation_view(item))
    return views


def sum_partition_plan_allocation_view(view: PartitionPlanAllocationView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_grace_days = int(view.grace_days)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_schema_version) + float(parsed_grace_days) + float(parsed_updated_at)


@dataclass
class PartitionPlanAllocationDesk:
    """Moves partition plan allocations through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanAllocationStore
    validator: PartitionPlanAllocationValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan allocation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_partition_plan_allocation_desk(
    store: PartitionPlanAllocationStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanAllocationDesk:
    return PartitionPlanAllocationDesk(
        store=store,
        validator=default_partition_plan_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_allocation_engine(flags),
    )


def probe_partition_plan_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_partition_plan_allocation(score: float) -> str:
    """Names the band a partition plan allocation score falls in."""
    if score < 19.6:
        return "low"
    if score < 23.5:
        return "watch"
    if score < 32.6:
        return "medium"
    return "high"


def partition_plan_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def partition_plan_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
