"""Capped partition plan adjustments: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedPartitionPlanAdjustmentStatus(StrEnum):
    """Where a capped partition plan adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedPartitionPlanAdjustment:
    """One capped partition plan adjustment, with what the planners need to act on it."""

    code: str
    title: str
    timezone: str
    discount: float
    maximum: float
    revision: int
    created_at: int
    status: CappedPartitionPlanAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPartitionPlanAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedPartitionPlanAdjustmentStatus) -> bool:
        match self.status:
            case CappedPartitionPlanAdjustmentStatus.PLANNED:
                return next_ == CappedPartitionPlanAdjustmentStatus.IN_PROGRESS or next_ == CappedPartitionPlanAdjustmentStatus.CANCELLED
            case CappedPartitionPlanAdjustmentStatus.SCHEDULED:
                return next_ == CappedPartitionPlanAdjustmentStatus.CANCELLED
            case CappedPartitionPlanAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case CappedPartitionPlanAdjustmentStatus.COMPLETED | CappedPartitionPlanAdjustmentStatus.CANCELLED:
                        return True
                return False
            case CappedPartitionPlanAdjustmentStatus.COMPLETED:
                match next_:
                    case CappedPartitionPlanAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedPartitionPlanAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped partition plan adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_value(self) -> float:
        return round(float(self.created_at) - self.maximum, 2)

    def copy(self) -> CappedPartitionPlanAdjustment:
        return CappedPartitionPlanAdjustment(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            discount=self.discount,
            maximum=self.maximum,
            revision=self.revision,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_partition_plan_adjustment(code: str, title: str) -> CappedPartitionPlanAdjustment:
    """Starts a capped partition plan adjustment in status planned."""
    return CappedPartitionPlanAdjustment(
        code=code,
        title=title,
        timezone="",
        discount=0.0,
        maximum=0.0,
        revision=0,
        created_at=0,
        status=CappedPartitionPlanAdjustmentStatus.PLANNED,
    )


class CappedPartitionPlanAdjustmentRule(Protocol):
    """A rule a capped partition plan adjustment must pass. Check returns its problems, or none."""

    def check(self, item: CappedPartitionPlanAdjustment) -> list[str]: ...


@dataclass
class CappedPartitionPlanAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: CappedPartitionPlanAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPartitionPlanAdjustmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedPartitionPlanAdjustment) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedPartitionPlanAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: CappedPartitionPlanAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPartitionPlanAdjustmentTimezoneLengthRule:
    max_length: int

    def check(self, item: CappedPartitionPlanAdjustment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPartitionPlanAdjustmentValidator:
    """Runs every rule of a capped partition plan adjustment."""

    rules: list[CappedPartitionPlanAdjustmentRule]

    def validate(self, item: CappedPartitionPlanAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedPartitionPlanAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPartitionPlanAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_partition_plan_adjustment_validator() -> CappedPartitionPlanAdjustmentValidator:
    return CappedPartitionPlanAdjustmentValidator(
        rules=[CappedPartitionPlanAdjustmentCodeLengthRule(max_length=80), CappedPartitionPlanAdjustmentRevisionRangeRule(min=86400, max=86400), CappedPartitionPlanAdjustmentRequiredCodeRule(message="capped partition plan adjustment needs this field"), CappedPartitionPlanAdjustmentTimezoneLengthRule(max_length=80)],
    )


class CappedPartitionPlanAdjustmentStore(Protocol):
    """Keeps capped partition plan adjustments by code."""

    def find(self, code: str) -> CappedPartitionPlanAdjustment | None: ...

    def save(self, item: CappedPartitionPlanAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPartitionPlanAdjustment]: ...


@dataclass
class MemoryCappedPartitionPlanAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPartitionPlanAdjustment]
    order: list[str]

    def find(self, code: str) -> CappedPartitionPlanAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPartitionPlanAdjustment) -> None:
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

    def list(self) -> list[CappedPartitionPlanAdjustment]:
        out: list[CappedPartitionPlanAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_partition_plan_adjustment_store() -> CappedPartitionPlanAdjustmentStore:
    return MemoryCappedPartitionPlanAdjustmentStore(items={}, order=[])


@dataclass
class CachedCappedPartitionPlanAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPartitionPlanAdjustmentStore
    entries: dict[str, CappedPartitionPlanAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPartitionPlanAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPartitionPlanAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPartitionPlanAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPartitionPlanAdjustment]:
        return self.inner.list()


def new_cached_capped_partition_plan_adjustment_store(
    inner: MemoryCappedPartitionPlanAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> CappedPartitionPlanAdjustmentStore:
    return CachedCappedPartitionPlanAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPartitionPlanAdjustmentQuery:
    """Selects capped partition plan adjustments. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPartitionPlanAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPartitionPlanAdjustment]) -> list[CappedPartitionPlanAdjustment]:
        matched: list[CappedPartitionPlanAdjustment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_partition_plan_adjustments(
    store: CappedPartitionPlanAdjustmentStore,
    query: CappedPartitionPlanAdjustmentQuery,
) -> list[CappedPartitionPlanAdjustment]:
    return query.apply(store.list())


class CappedPartitionPlanAdjustmentModifier(Protocol):
    """One step of the capped partition plan adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedPartitionPlanAdjustment, value: float) -> float: ...


@dataclass
class CappedPartitionPlanAdjustmentMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: CappedPartitionPlanAdjustment, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class CapCappedPartitionPlanAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedPartitionPlanAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleCappedPartitionPlanAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedPartitionPlanAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedPartitionPlanAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedPartitionPlanAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedPartitionPlanAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedPartitionPlanAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedPartitionPlanAdjustmentEngine:
    """Runs the capped partition plan adjustment steps in order and keeps a trace of each."""

    steps: list[CappedPartitionPlanAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedPartitionPlanAdjustment) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedPartitionPlanAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_partition_plan_adjustment_engine() -> CappedPartitionPlanAdjustmentEngine:
    return CappedPartitionPlanAdjustmentEngine(
        steps=[CappedPartitionPlanAdjustmentMaximumOffsetAdjuster(weight=0.61), CapCappedPartitionPlanAdjustmentAdjuster(cap=16463.0), TitleCappedPartitionPlanAdjustmentAdjuster(factors={"south": 1.34}), RoundingCappedPartitionPlanAdjustmentAdjuster(step=5.0), TieredCappedPartitionPlanAdjustmentAdjuster(bounds=[1420.0, 4246.0], rates=[1.01, 0.92])],
        trace=[],
        floor=1.1,
        ceiling=69842.5,
    )


@dataclass
class CappedPartitionPlanAdjustmentView:
    """How screens and exports show a capped partition plan adjustment."""

    code: str
    title_text: str
    timezone: str
    discount_text: str
    maximum: str
    revision_text: str
    created_at: str
    status_label: str


def to_capped_partition_plan_adjustment_view(
    item: CappedPartitionPlanAdjustment,
) -> CappedPartitionPlanAdjustmentView:
    return CappedPartitionPlanAdjustmentView(
        code=truncate(item.code, 80),
        title_text=item.title,
        timezone=item.timezone,
        discount_text=format(item.discount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        revision_text=str(item.revision),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_partition_plan_adjustment_views(
    items: list[CappedPartitionPlanAdjustment],
) -> list[CappedPartitionPlanAdjustmentView]:
    views: list[CappedPartitionPlanAdjustmentView] = []
    for item in items:
        views.append(to_capped_partition_plan_adjustment_view(item))
    return views


def sum_capped_partition_plan_adjustment_view(view: CappedPartitionPlanAdjustmentView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_maximum = float(view.maximum)
    parsed_revision = int(view.revision_text)
    return parsed_discount + parsed_maximum + float(parsed_revision)


@dataclass
class CappedPartitionPlanAdjustmentManager:
    """Moves capped partition plan adjustments through their life cycle and keeps a journal of what it did."""

    store: CappedPartitionPlanAdjustmentStore
    validator: CappedPartitionPlanAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: CappedPartitionPlanAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped partition plan adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedPartitionPlanAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped partition plan adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedPartitionPlanAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped partition plan adjustment {code} not found")
        result = self.engine.compute(item)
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


def new_capped_partition_plan_adjustment_manager(
    store: CappedPartitionPlanAdjustmentStore,
    clock: Clock,
) -> CappedPartitionPlanAdjustmentManager:
    return CappedPartitionPlanAdjustmentManager(
        store=store,
        validator=default_capped_partition_plan_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_partition_plan_adjustment_engine(),
    )


def capped_partition_plan_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30628.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30628.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_partition_plan_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-partition-plan-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
