"""Tag policy adjustments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TagPolicyAdjustmentStatus(StrEnum):
    """Where a tag policy adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TagPolicyAdjustment:
    """A tag policy adjustment as the tag policy team keeps it."""

    code: str
    title: str
    maximum: float
    currency: str
    budget: float
    priority: int
    null_ratio: float
    visible: bool
    capacity: int
    batch_size: int
    status: TagPolicyAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyAdjustmentStatus) -> bool:
        match self.status:
            case TagPolicyAdjustmentStatus.PLANNED:
                match next_:
                    case TagPolicyAdjustmentStatus.SCHEDULED:
                        return True
                return False
            case TagPolicyAdjustmentStatus.SCHEDULED:
                match next_:
                    case TagPolicyAdjustmentStatus.CANCELLED:
                        return True
                return False
            case TagPolicyAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case TagPolicyAdjustmentStatus.COMPLETED | TagPolicyAdjustmentStatus.CANCELLED:
                        return True
                return False
            case TagPolicyAdjustmentStatus.COMPLETED:
                return next_ == TagPolicyAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: TagPolicyAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tag policy adjustment'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.budget - float(self.batch_size), 2)

    def copy(self) -> TagPolicyAdjustment:
        return TagPolicyAdjustment(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            currency=self.currency,
            budget=self.budget,
            priority=self.priority,
            null_ratio=self.null_ratio,
            visible=self.visible,
            capacity=self.capacity,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_adjustment(code: str, title: str) -> TagPolicyAdjustment:
    """Starts a tag policy adjustment in status planned."""
    return TagPolicyAdjustment(
        code=code,
        title=title,
        maximum=0.0,
        currency="",
        budget=0.0,
        priority=0,
        null_ratio=0.0,
        visible=False,
        capacity=0,
        batch_size=0,
        status=TagPolicyAdjustmentStatus.PLANNED,
    )


class TagPolicyAdjustmentRule(Protocol):
    """A rule a tag policy adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyAdjustment) -> list[str]: ...


@dataclass
class TagPolicyAdjustmentCurrencyLengthRule:
    max_length: int

    def check(self, item: TagPolicyAdjustment) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: TagPolicyAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyAdjustmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyAdjustment) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyAdjustmentVisibleGuardRule:
    limit: float

    def check(self, item: TagPolicyAdjustment) -> list[str]:
        if item.visible and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while visible"]
        return []


@dataclass
class TagPolicyAdjustmentValidator:
    """Runs every rule of a tag policy adjustment."""

    rules: list[TagPolicyAdjustmentRule]

    def validate(self, item: TagPolicyAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_adjustment_validator() -> TagPolicyAdjustmentValidator:
    return TagPolicyAdjustmentValidator(
        rules=[TagPolicyAdjustmentCurrencyLengthRule(max_length=80), TagPolicyAdjustmentCodePrefixRule(prefix="ACM"), TagPolicyAdjustmentRequiredTitleRule(message="tag policy adjustment needs this field"), TagPolicyAdjustmentMaximumRangeRule(min=3.7, max=1452.4), TagPolicyAdjustmentVisibleGuardRule(limit=2.7)],
    )


class TagPolicyAdjustmentStore(Protocol):
    """Keeps tag policy adjustments by code."""

    def find(self, code: str) -> TagPolicyAdjustment | None: ...

    def save(self, item: TagPolicyAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyAdjustment]: ...


@dataclass
class MemoryTagPolicyAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyAdjustment]
    order: list[str]

    def find(self, code: str) -> TagPolicyAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyAdjustment) -> None:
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

    def list(self) -> list[TagPolicyAdjustment]:
        out: list[TagPolicyAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_adjustment_store() -> TagPolicyAdjustmentStore:
    return MemoryTagPolicyAdjustmentStore(items={}, order=[])


@dataclass
class CachedTagPolicyAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyAdjustmentStore
    entries: dict[str, TagPolicyAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyAdjustment]:
        return self.inner.list()


def new_cached_tag_policy_adjustment_store(
    inner: MemoryTagPolicyAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyAdjustmentStore:
    return CachedTagPolicyAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyAdjustmentQuery:
    """Selects tag policy adjustments. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyAdjustment]) -> list[TagPolicyAdjustment]:
        matched: list[TagPolicyAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_adjustments(
    store: TagPolicyAdjustmentStore,
    query: TagPolicyAdjustmentQuery,
) -> list[TagPolicyAdjustment]:
    return query.apply(store.list())


class TagPolicyAdjustmentModifier(Protocol):
    """One step of the tag policy adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyAdjustment, value: float) -> float: ...


@dataclass
class PercentTagPolicyAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTagPolicyAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTagPolicyAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TagPolicyAdjustmentNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: TagPolicyAdjustment, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumTagPolicyAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TagPolicyAdjustmentEngine:
    """Runs the tag policy adjustment steps in order and keeps a trace of each."""

    steps: list[TagPolicyAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicyAdjustment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_adjustment_engine() -> TagPolicyAdjustmentEngine:
    return TagPolicyAdjustmentEngine(
        steps=[PercentTagPolicyAdjustmentAdjuster(percent=-10.2), CapTagPolicyAdjustmentAdjuster(cap=34389.0), TieredTagPolicyAdjustmentAdjuster(bounds=[621.0, 1610.0, 7196.0, 9149.0], rates=[0.89, 1.17, 1.05, 0.9]), TagPolicyAdjustmentNullRatioOffsetAdjuster(weight=1.03), MinimumTagPolicyAdjustmentAdjuster(minimum=32.4)],
        trace=[],
        floor=2.3,
        ceiling=11140.5,
    )


@dataclass
class TagPolicyAdjustmentCoordinator:
    """Moves tag policy adjustments through their life cycle and keeps a journal of what it did."""

    store: TagPolicyAdjustmentStore
    validator: TagPolicyAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy adjustment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_tag_policy_adjustment_coordinator(
    store: TagPolicyAdjustmentStore,
    clock: Clock,
) -> TagPolicyAdjustmentCoordinator:
    return TagPolicyAdjustmentCoordinator(
        store=store,
        validator=default_tag_policy_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_adjustment_engine(),
    )


def classify_tag_policy_adjustment(score: float) -> str:
    """Names the band a tag policy adjustment score falls in."""
    if score < 26.5:
        return "low"
    if score < 34.4:
        return "high"
    if score < 52.0:
        return "elevated"
    if score < 66.6:
        return "critical"
    return "ok"


def tag_policy_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def tag_policy_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86843.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86843.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tag_policy_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
