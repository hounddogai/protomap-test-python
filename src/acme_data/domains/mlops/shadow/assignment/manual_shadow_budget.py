"""Manual shadow budgets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ManualShadowBudgetStatus(StrEnum):
    """Where a manual shadow budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualShadowBudget:
    """A manual shadow budget as the shadow team keeps it."""

    code: str
    title: str
    capacity: int
    source: str
    weight: float
    status: ManualShadowBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualShadowBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualShadowBudgetStatus) -> bool:
        match self.status:
            case ManualShadowBudgetStatus.DRAFT:
                match next_:
                    case ManualShadowBudgetStatus.PENDING | ManualShadowBudgetStatus.SUSPENDED:
                        return True
                return False
            case ManualShadowBudgetStatus.PENDING:
                match next_:
                    case ManualShadowBudgetStatus.CLOSED:
                        return True
                return False
            case ManualShadowBudgetStatus.ACTIVE:
                match next_:
                    case ManualShadowBudgetStatus.CLOSED:
                        return True
                return False
            case ManualShadowBudgetStatus.SUSPENDED:
                match next_:
                    case ManualShadowBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualShadowBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual shadow budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(self.weight * float(self.capacity), 2)

    def copy(self) -> ManualShadowBudget:
        return ManualShadowBudget(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            source=self.source,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_shadow_budget(code: str, title: str) -> ManualShadowBudget:
    """Starts a manual shadow budget in status draft."""
    return ManualShadowBudget(
        code=code,
        title=title,
        capacity=0,
        source="",
        weight=0.0,
        status=ManualShadowBudgetStatus.DRAFT,
    )


class ManualShadowBudgetRule(Protocol):
    """A rule a manual shadow budget must pass. Check returns its problems, or none."""

    def check(self, item: ManualShadowBudget) -> list[str]: ...


@dataclass
class ManualShadowBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ManualShadowBudget) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ManualShadowBudgetRequiredSourceRule:
    message: str

    def check(self, item: ManualShadowBudget) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualShadowBudgetTitleLengthRule:
    max_length: int

    def check(self, item: ManualShadowBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualShadowBudgetValidator:
    """Runs every rule of a manual shadow budget."""

    rules: list[ManualShadowBudgetRule]

    def validate(self, item: ManualShadowBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualShadowBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualShadowBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_shadow_budget_validator() -> ManualShadowBudgetValidator:
    return ManualShadowBudgetValidator(
        rules=[ManualShadowBudgetCapacityRangeRule(min=3600, max=86400), ManualShadowBudgetRequiredSourceRule(message="manual shadow budget needs a value"), ManualShadowBudgetTitleLengthRule(max_length=1000)],
    )


class ManualShadowBudgetStore(Protocol):
    """Keeps manual shadow budgets by code."""

    def find(self, code: str) -> ManualShadowBudget | None: ...

    def save(self, item: ManualShadowBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualShadowBudget]: ...


@dataclass
class MemoryManualShadowBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualShadowBudget]
    order: list[str]

    def find(self, code: str) -> ManualShadowBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualShadowBudget) -> None:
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

    def list(self) -> list[ManualShadowBudget]:
        out: list[ManualShadowBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_shadow_budget_store() -> ManualShadowBudgetStore:
    return MemoryManualShadowBudgetStore(items={}, order=[])


@dataclass
class CachedManualShadowBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualShadowBudgetStore
    entries: dict[str, ManualShadowBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualShadowBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualShadowBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualShadowBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualShadowBudget]:
        return self.inner.list()


def new_cached_manual_shadow_budget_store(
    inner: MemoryManualShadowBudgetStore,
    ttl: int,
    clock: Clock,
) -> ManualShadowBudgetStore:
    return CachedManualShadowBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualShadowBudgetQuery:
    """Selects manual shadow budgets. Empty fields match all."""

    source: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualShadowBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualShadowBudget]) -> list[ManualShadowBudget]:
        matched: list[ManualShadowBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_shadow_budgets(
    store: ManualShadowBudgetStore,
    query: ManualShadowBudgetQuery,
) -> list[ManualShadowBudget]:
    return query.apply(store.list())


class ManualShadowBudgetModifier(Protocol):
    """One step of the manual shadow budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualShadowBudget, value: float) -> float: ...


@dataclass
class ManualShadowBudgetWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ManualShadowBudget, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentManualShadowBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualShadowBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualShadowBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualShadowBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualShadowBudgetEngine:
    """Runs the manual shadow budget steps in order and keeps a trace of each."""

    steps: list[ManualShadowBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualShadowBudget) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ManualShadowBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_shadow_budget_engine() -> ManualShadowBudgetEngine:
    return ManualShadowBudgetEngine(
        steps=[ManualShadowBudgetWeightOffsetAdjuster(weight=1.55), PercentManualShadowBudgetAdjuster(percent=17.3), TieredManualShadowBudgetAdjuster(bounds=[686.0, 2457.0, 2778.0, 8112.0], rates=[0.99, 1.08, 1.01, 0.96])],
        trace=[],
        floor=4.7,
        ceiling=58844.9,
    )


@dataclass
class ManualShadowBudgetManager:
    """Moves manual shadow budgets through their life cycle and keeps a journal of what it did."""

    store: ManualShadowBudgetStore
    validator: ManualShadowBudgetValidator
    clock: Clock
    journal: list[str]
    engine: ManualShadowBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual shadow budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualShadowBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual shadow budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualShadowBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual shadow budget {code} not found")
        result = self.engine.price(item)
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


def new_manual_shadow_budget_manager(store: ManualShadowBudgetStore, clock: Clock) -> ManualShadowBudgetManager:
    return ManualShadowBudgetManager(
        store=store,
        validator=default_manual_shadow_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_shadow_budget_engine(),
    )


def manual_shadow_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_manual_shadow_budget(score: float) -> str:
    """Names the band a manual shadow budget score falls in."""
    if score < 27.0:
        return "high"
    if score < 92.5:
        return "critical"
    return "watch"


def manual_shadow_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_shadow_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
