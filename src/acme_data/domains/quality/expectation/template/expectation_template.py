"""Expectation templates: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExpectationTemplateStatus(StrEnum):
    """Where a expectation template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExpectationTemplate:
    """One expectation template, with what the planners need to act on it."""

    code: str
    label: str
    unit: str
    archived: bool
    quantity: int
    status: ExpectationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExpectationTemplateStatus) -> bool:
        match self.status:
            case ExpectationTemplateStatus.PLANNED:
                return next_ == ExpectationTemplateStatus.SCHEDULED
            case ExpectationTemplateStatus.SCHEDULED:
                return next_ == ExpectationTemplateStatus.IN_PROGRESS or next_ == ExpectationTemplateStatus.COMPLETED
            case ExpectationTemplateStatus.IN_PROGRESS:
                return next_ == ExpectationTemplateStatus.COMPLETED or next_ == ExpectationTemplateStatus.CANCELLED
            case ExpectationTemplateStatus.COMPLETED:
                match next_:
                    case ExpectationTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ExpectationTemplate:
        return ExpectationTemplate(
            code=self.code,
            label=self.label,
            unit=self.unit,
            archived=self.archived,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_expectation_template(code: str, label: str) -> ExpectationTemplate:
    """Starts a expectation template in status planned."""
    return ExpectationTemplate(
        code=code,
        label=label,
        unit="",
        archived=False,
        quantity=0,
        status=ExpectationTemplateStatus.PLANNED,
    )


class ExpectationTemplateStore(Protocol):
    """Keeps expectation templates by code."""

    def find(self, code: str) -> ExpectationTemplate | None: ...

    def save(self, item: ExpectationTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationTemplate]: ...


@dataclass
class MemoryExpectationTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationTemplate]
    order: list[str]

    def find(self, code: str) -> ExpectationTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationTemplate) -> None:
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

    def list(self) -> list[ExpectationTemplate]:
        out: list[ExpectationTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_template_store() -> ExpectationTemplateStore:
    return MemoryExpectationTemplateStore(items={}, order=[])


@dataclass
class CachedExpectationTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationTemplateStore
    entries: dict[str, ExpectationTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationTemplate]:
        return self.inner.list()


def new_cached_expectation_template_store(
    inner: MemoryExpectationTemplateStore,
    ttl: int,
    clock: Clock,
) -> ExpectationTemplateStore:
    return CachedExpectationTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationTemplateQuery:
    """Selects expectation templates. Empty fields match all."""

    unit: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationTemplate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationTemplate]) -> list[ExpectationTemplate]:
        matched: list[ExpectationTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_templates(
    store: ExpectationTemplateStore,
    query: ExpectationTemplateQuery,
) -> list[ExpectationTemplate]:
    return query.apply(store.list())


class ExpectationTemplateAdjuster(Protocol):
    """One step of the expectation template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationTemplate, value: float) -> float: ...


@dataclass
class MinimumExpectationTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExpectationTemplateQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ExpectationTemplate, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedExpectationTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExpectationTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationTemplateEngine:
    """Runs the expectation template steps in order and keeps a trace of each."""

    steps: list[ExpectationTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExpectationTemplate) -> float:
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

    def evaluate_all(self, items: list[ExpectationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_expectation_template_engine(flags: Registry) -> ExpectationTemplateEngine:
    return ExpectationTemplateEngine(
        steps=[MinimumExpectationTemplateAdjuster(minimum=20.1), ExpectationTemplateQuantityOffsetAdjuster(weight=1.95), FlaggedExpectationTemplateAdjuster(flags=flags, flag="expectation-template-seasonal", percent=4.2), RoundingExpectationTemplateAdjuster(step=0.5)],
        trace=[],
        floor=2.2,
        ceiling=30439.5,
    )


def probe_expectation_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def expectation_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8527.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8527.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_expectation_template_code(code: str) -> str:
    """Puts a expectation template code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"
