"""Batched exposure plans: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedExposurePlanStatus(StrEnum):
    """Where a batched exposure plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedExposurePlan:
    """A batched exposure plan as the exposure team keeps it."""

    code: str
    title: str
    notes: str
    cost: float
    retries: int
    minimum: float
    category: str
    contact_email: str
    status: BatchedExposurePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExposurePlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedExposurePlanStatus) -> bool:
        match self.status:
            case BatchedExposurePlanStatus.PLANNED:
                return next_ == BatchedExposurePlanStatus.IN_PROGRESS or next_ == BatchedExposurePlanStatus.COMPLETED
            case BatchedExposurePlanStatus.SCHEDULED:
                match next_:
                    case BatchedExposurePlanStatus.COMPLETED | BatchedExposurePlanStatus.CANCELLED:
                        return True
                return False
            case BatchedExposurePlanStatus.IN_PROGRESS:
                match next_:
                    case BatchedExposurePlanStatus.COMPLETED | BatchedExposurePlanStatus.CANCELLED:
                        return True
                return False
            case BatchedExposurePlanStatus.COMPLETED:
                match next_:
                    case BatchedExposurePlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedExposurePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched exposure plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(self.cost * float(self.retries), 2)

    def copy(self) -> BatchedExposurePlan:
        return BatchedExposurePlan(
            code=self.code,
            title=self.title,
            notes=self.notes,
            cost=self.cost,
            retries=self.retries,
            minimum=self.minimum,
            category=self.category,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_exposure_plan(code: str, title: str) -> BatchedExposurePlan:
    """Starts a batched exposure plan in status planned."""
    return BatchedExposurePlan(
        code=code,
        title=title,
        notes="",
        cost=0.0,
        retries=0,
        minimum=0.0,
        category="",
        contact_email="",
        status=BatchedExposurePlanStatus.PLANNED,
    )


class BatchedExposurePlanRule(Protocol):
    """A rule a batched exposure plan must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExposurePlan) -> list[str]: ...


@dataclass
class BatchedExposurePlanRequiredCodeRule:
    message: str

    def check(self, item: BatchedExposurePlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposurePlanRequiredNotesRule:
    message: str

    def check(self, item: BatchedExposurePlan) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposurePlanRequiredTitleRule:
    message: str

    def check(self, item: BatchedExposurePlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposurePlanRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExposurePlan) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class BatchedExposurePlanTitleLengthRule:
    max_length: int

    def check(self, item: BatchedExposurePlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposurePlanNotesLengthRule:
    max_length: int

    def check(self, item: BatchedExposurePlan) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposurePlanValidator:
    """Runs every rule of a batched exposure plan."""

    rules: list[BatchedExposurePlanRule]

    def validate(self, item: BatchedExposurePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedExposurePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExposurePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_exposure_plan_validator() -> BatchedExposurePlanValidator:
    return BatchedExposurePlanValidator(
        rules=[BatchedExposurePlanRequiredCodeRule(message="batched exposure plan needs an entry"), BatchedExposurePlanRequiredNotesRule(message="batched exposure plan needs this field"), BatchedExposurePlanRequiredTitleRule(message="batched exposure plan needs a value"), BatchedExposurePlanRetriesRangeRule(min=3600, max=86400), BatchedExposurePlanTitleLengthRule(max_length=255), BatchedExposurePlanNotesLengthRule(max_length=255)],
    )


class BatchedExposurePlanStore(Protocol):
    """Keeps batched exposure plans by code."""

    def find(self, code: str) -> BatchedExposurePlan | None: ...

    def save(self, item: BatchedExposurePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExposurePlan]: ...


@dataclass
class MemoryBatchedExposurePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExposurePlan]
    order: list[str]

    def find(self, code: str) -> BatchedExposurePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExposurePlan) -> None:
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

    def list(self) -> list[BatchedExposurePlan]:
        out: list[BatchedExposurePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_exposure_plan_store() -> BatchedExposurePlanStore:
    return MemoryBatchedExposurePlanStore(items={}, order=[])


@dataclass
class CachedBatchedExposurePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExposurePlanStore
    entries: dict[str, BatchedExposurePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExposurePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExposurePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExposurePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExposurePlan]:
        return self.inner.list()


def new_cached_batched_exposure_plan_store(
    inner: MemoryBatchedExposurePlanStore,
    ttl: int,
    clock: Clock,
) -> BatchedExposurePlanStore:
    return CachedBatchedExposurePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExposurePlanQuery:
    """Selects batched exposure plans. Empty fields match all."""

    category: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExposurePlan) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExposurePlan]) -> list[BatchedExposurePlan]:
        matched: list[BatchedExposurePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_exposure_plans(
    store: BatchedExposurePlanStore,
    query: BatchedExposurePlanQuery,
) -> list[BatchedExposurePlan]:
    return query.apply(store.list())


class BatchedExposurePlanFactor(Protocol):
    """One step of the batched exposure plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExposurePlan, value: float) -> float: ...


@dataclass
class MinimumBatchedExposurePlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExposurePlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedExposurePlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExposurePlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryBatchedExposurePlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: BatchedExposurePlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedExposurePlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExposurePlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedExposurePlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExposurePlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedExposurePlanEngine:
    """Runs the batched exposure plan steps in order and keeps a trace of each."""

    steps: list[BatchedExposurePlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedExposurePlan) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExposurePlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_exposure_plan_engine() -> BatchedExposurePlanEngine:
    return BatchedExposurePlanEngine(
        steps=[MinimumBatchedExposurePlanAdjuster(minimum=26.4), PercentBatchedExposurePlanAdjuster(percent=13.6), CategoryBatchedExposurePlanAdjuster(factors={"west": 1.2, "north": 0.87}), TieredBatchedExposurePlanAdjuster(bounds=[7072.0, 7264.0, 7756.0, 9853.0], rates=[1.07, 1.19, 0.97, 0.84]), CapBatchedExposurePlanAdjuster(cap=43056.0)],
        trace=[],
        floor=0.4,
        ceiling=28474.6,
    )


@dataclass
class BatchedExposurePlanDesk:
    """Moves batched exposure plans through their life cycle and keeps a journal of what it did."""

    store: BatchedExposurePlanStore
    validator: BatchedExposurePlanValidator
    clock: Clock
    journal: list[str]
    engine: BatchedExposurePlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExposurePlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExposurePlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure plan {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_exposure_plan_desk(store: BatchedExposurePlanStore, clock: Clock) -> BatchedExposurePlanDesk:
    return BatchedExposurePlanDesk(
        store=store,
        validator=default_batched_exposure_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_exposure_plan_engine(),
    )


def probe_batched_exposure_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-exposure-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_exposure_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97641.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97641.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_exposure_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_batched_exposure_plan(score: float) -> str:
    """Names the band a batched exposure plan score falls in."""
    if score < 38.2:
        return "medium"
    if score < 65.2:
        return "high"
    if score < 99.5:
        return "minimal"
    return "critical"
