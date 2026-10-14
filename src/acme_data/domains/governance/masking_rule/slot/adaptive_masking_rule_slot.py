"""Adaptive masking rule slots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveMaskingRuleSlotStatus(StrEnum):
    """Where a adaptive masking rule slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveMaskingRuleSlot:
    """The record of a adaptive masking rule slot and its current status."""

    code: str
    label: str
    category: str
    column: str
    sample_rate: float
    partition: str
    status: AdaptiveMaskingRuleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMaskingRuleSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMaskingRuleSlotStatus) -> bool:
        match self.status:
            case AdaptiveMaskingRuleSlotStatus.PLANNED:
                return next_ == AdaptiveMaskingRuleSlotStatus.COMPLETED
            case AdaptiveMaskingRuleSlotStatus.SCHEDULED:
                return next_ == AdaptiveMaskingRuleSlotStatus.COMPLETED
            case AdaptiveMaskingRuleSlotStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveMaskingRuleSlotStatus.COMPLETED | AdaptiveMaskingRuleSlotStatus.CANCELLED:
                        return True
                return False
            case AdaptiveMaskingRuleSlotStatus.COMPLETED:
                return next_ == AdaptiveMaskingRuleSlotStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveMaskingRuleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive masking rule slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive masking rule slot'} {self.code}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> AdaptiveMaskingRuleSlot:
        return AdaptiveMaskingRuleSlot(
            code=self.code,
            label=self.label,
            category=self.category,
            column=self.column,
            sample_rate=self.sample_rate,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_masking_rule_slot(code: str, label: str) -> AdaptiveMaskingRuleSlot:
    """Starts a adaptive masking rule slot in status planned."""
    return AdaptiveMaskingRuleSlot(
        code=code,
        label=label,
        category="",
        column="",
        sample_rate=0.0,
        partition="",
        status=AdaptiveMaskingRuleSlotStatus.PLANNED,
    )


class AdaptiveMaskingRuleSlotRule(Protocol):
    """A rule a adaptive masking rule slot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMaskingRuleSlot) -> list[str]: ...


@dataclass
class AdaptiveMaskingRuleSlotRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveMaskingRuleSlot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMaskingRuleSlotCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveMaskingRuleSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMaskingRuleSlotSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveMaskingRuleSlot) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveMaskingRuleSlotValidator:
    """Runs every rule of a adaptive masking rule slot."""

    rules: list[AdaptiveMaskingRuleSlotRule]

    def validate(self, item: AdaptiveMaskingRuleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveMaskingRuleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMaskingRuleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_masking_rule_slot_validator() -> AdaptiveMaskingRuleSlotValidator:
    return AdaptiveMaskingRuleSlotValidator(
        rules=[AdaptiveMaskingRuleSlotRequiredColumnRule(message="adaptive masking rule slot needs an entry"), AdaptiveMaskingRuleSlotCodeLengthRule(max_length=86400), AdaptiveMaskingRuleSlotSampleRateRangeRule(min=5.4, max=1846.3)],
    )


class AdaptiveMaskingRuleSlotStore(Protocol):
    """Keeps adaptive masking rule slots by code."""

    def find(self, code: str) -> AdaptiveMaskingRuleSlot | None: ...

    def save(self, item: AdaptiveMaskingRuleSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMaskingRuleSlot]: ...


@dataclass
class MemoryAdaptiveMaskingRuleSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMaskingRuleSlot]
    order: list[str]

    def find(self, code: str) -> AdaptiveMaskingRuleSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMaskingRuleSlot) -> None:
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

    def list(self) -> list[AdaptiveMaskingRuleSlot]:
        out: list[AdaptiveMaskingRuleSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_masking_rule_slot_store() -> AdaptiveMaskingRuleSlotStore:
    return MemoryAdaptiveMaskingRuleSlotStore(items={}, order=[])


@dataclass
class CachedAdaptiveMaskingRuleSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMaskingRuleSlotStore
    entries: dict[str, AdaptiveMaskingRuleSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMaskingRuleSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMaskingRuleSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMaskingRuleSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMaskingRuleSlot]:
        return self.inner.list()


def new_cached_adaptive_masking_rule_slot_store(
    inner: MemoryAdaptiveMaskingRuleSlotStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMaskingRuleSlotStore:
    return CachedAdaptiveMaskingRuleSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMaskingRuleSlotQuery:
    """Selects adaptive masking rule slots. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMaskingRuleSlot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMaskingRuleSlot]) -> list[AdaptiveMaskingRuleSlot]:
        matched: list[AdaptiveMaskingRuleSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_masking_rule_slots(
    store: AdaptiveMaskingRuleSlotStore,
    query: AdaptiveMaskingRuleSlotQuery,
) -> list[AdaptiveMaskingRuleSlot]:
    return query.apply(store.list())


class AdaptiveMaskingRuleSlotAdjuster(Protocol):
    """One step of the adaptive masking rule slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMaskingRuleSlot, value: float) -> float: ...


@dataclass
class CapAdaptiveMaskingRuleSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveMaskingRuleSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveMaskingRuleSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveMaskingRuleSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryAdaptiveMaskingRuleSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: AdaptiveMaskingRuleSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveMaskingRuleSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveMaskingRuleSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveMaskingRuleSlotEngine:
    """Runs the adaptive masking rule slot steps in order and keeps a trace of each."""

    steps: list[AdaptiveMaskingRuleSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveMaskingRuleSlot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveMaskingRuleSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_masking_rule_slot_engine(flags: Registry) -> AdaptiveMaskingRuleSlotEngine:
    return AdaptiveMaskingRuleSlotEngine(
        steps=[CapAdaptiveMaskingRuleSlotAdjuster(cap=30949.0), PercentAdaptiveMaskingRuleSlotAdjuster(percent=8.8), CategoryAdaptiveMaskingRuleSlotAdjuster(factors={"retail": 1.3, "south": 1.25, "east": 0.88}), FlaggedAdaptiveMaskingRuleSlotAdjuster(flags=flags, flag="adaptive-masking-rule-slot-legacy", percent=-8.8)],
        trace=[],
        floor=2.7,
        ceiling=97813.9,
    )


@dataclass
class AdaptiveMaskingRuleSlotView:
    """How screens and exports show a adaptive masking rule slot."""

    code: str
    label: str
    category: str
    column: str
    sample_rate: str
    partition_text: str
    status_label: str


def to_adaptive_masking_rule_slot_view(item: AdaptiveMaskingRuleSlot) -> AdaptiveMaskingRuleSlotView:
    return AdaptiveMaskingRuleSlotView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 80),
        category=item.category,
        column=truncate(item.column, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        partition_text=truncate(item.partition, 64),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_masking_rule_slot_views(items: list[AdaptiveMaskingRuleSlot]) -> list[AdaptiveMaskingRuleSlotView]:
    views: list[AdaptiveMaskingRuleSlotView] = []
    for item in items:
        views.append(to_adaptive_masking_rule_slot_view(item))
    return views


def sum_adaptive_masking_rule_slot_view(view: AdaptiveMaskingRuleSlotView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


def probe_adaptive_masking_rule_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-masking-rule-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_masking_rule_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89561.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89561.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_masking_rule_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_masking_rule_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
