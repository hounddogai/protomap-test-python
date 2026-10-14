"""Pending dead letter budgets: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingDeadLetterBudgetStatus(StrEnum):
    """Where a pending dead letter budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingDeadLetterBudget:
    """A pending dead letter budget. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    score: float
    cost: float
    status: PendingDeadLetterBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeadLetterBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingDeadLetterBudgetStatus) -> bool:
        match self.status:
            case PendingDeadLetterBudgetStatus.DRAFT:
                match next_:
                    case PendingDeadLetterBudgetStatus.ACTIVE:
                        return True
                return False
            case PendingDeadLetterBudgetStatus.PENDING:
                match next_:
                    case PendingDeadLetterBudgetStatus.SUSPENDED:
                        return True
                return False
            case PendingDeadLetterBudgetStatus.ACTIVE:
                match next_:
                    case PendingDeadLetterBudgetStatus.CLOSED:
                        return True
                return False
            case PendingDeadLetterBudgetStatus.SUSPENDED:
                return next_ == PendingDeadLetterBudgetStatus.CLOSED
        return False

    def move_to(self, next_: PendingDeadLetterBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dead letter budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.score + self.cost, 2)

    def copy(self) -> PendingDeadLetterBudget:
        return PendingDeadLetterBudget(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            score=self.score,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_dead_letter_budget(code: str, name: str) -> PendingDeadLetterBudget:
    """Starts a pending dead letter budget in status draft."""
    return PendingDeadLetterBudget(
        code=code,
        name=name,
        grace_days=0,
        score=0.0,
        cost=0.0,
        status=PendingDeadLetterBudgetStatus.DRAFT,
    )


class PendingDeadLetterBudgetRule(Protocol):
    """A rule a pending dead letter budget must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeadLetterBudget) -> list[str]: ...


@dataclass
class PendingDeadLetterBudgetCodeLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterBudgetNameLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterBudgetCostRangeRule:
    min: float
    max: float

    def check(self, item: PendingDeadLetterBudget) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDeadLetterBudgetRequiredCodeRule:
    message: str

    def check(self, item: PendingDeadLetterBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterBudgetCodePrefixRule:
    prefix: str

    def check(self, item: PendingDeadLetterBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingDeadLetterBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingDeadLetterBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class PendingDeadLetterBudgetValidator:
    """Runs every rule of a pending dead letter budget."""

    rules: list[PendingDeadLetterBudgetRule]

    def validate(self, item: PendingDeadLetterBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDeadLetterBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeadLetterBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dead_letter_budget_validator() -> PendingDeadLetterBudgetValidator:
    return PendingDeadLetterBudgetValidator(
        rules=[PendingDeadLetterBudgetCodeLengthRule(max_length=64), PendingDeadLetterBudgetNameLengthRule(max_length=120), PendingDeadLetterBudgetCostRangeRule(min=3.5, max=3867.7), PendingDeadLetterBudgetRequiredCodeRule(message="pending dead letter budget needs a value"), PendingDeadLetterBudgetCodePrefixRule(prefix="REF"), PendingDeadLetterBudgetAllowedNameRule(allowed=["tiered"])],
    )


class PendingDeadLetterBudgetStore(Protocol):
    """Keeps pending dead letter budgets by code."""

    def find(self, code: str) -> PendingDeadLetterBudget | None: ...

    def save(self, item: PendingDeadLetterBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDeadLetterBudget]: ...


@dataclass
class MemoryPendingDeadLetterBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDeadLetterBudget]
    order: list[str]

    def find(self, code: str) -> PendingDeadLetterBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDeadLetterBudget) -> None:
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

    def list(self) -> list[PendingDeadLetterBudget]:
        out: list[PendingDeadLetterBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_dead_letter_budget_store() -> PendingDeadLetterBudgetStore:
    return MemoryPendingDeadLetterBudgetStore(items={}, order=[])


@dataclass
class CachedPendingDeadLetterBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDeadLetterBudgetStore
    entries: dict[str, PendingDeadLetterBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDeadLetterBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDeadLetterBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDeadLetterBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDeadLetterBudget]:
        return self.inner.list()


def new_cached_pending_dead_letter_budget_store(
    inner: MemoryPendingDeadLetterBudgetStore,
    ttl: int,
    clock: Clock,
) -> PendingDeadLetterBudgetStore:
    return CachedPendingDeadLetterBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDeadLetterBudgetQuery:
    """Selects pending dead letter budgets. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDeadLetterBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDeadLetterBudget]) -> list[PendingDeadLetterBudget]:
        matched: list[PendingDeadLetterBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_dead_letter_budgets(
    store: PendingDeadLetterBudgetStore,
    query: PendingDeadLetterBudgetQuery,
) -> list[PendingDeadLetterBudget]:
    return query.apply(store.list())


class PendingDeadLetterBudgetFactor(Protocol):
    """One step of the pending dead letter budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDeadLetterBudget, value: float) -> float: ...


@dataclass
class TieredPendingDeadLetterBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingDeadLetterBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingDeadLetterBudgetCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PendingDeadLetterBudget, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class RoundingPendingDeadLetterBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingDeadLetterBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPendingDeadLetterBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingDeadLetterBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingDeadLetterBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDeadLetterBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NamePendingDeadLetterBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingDeadLetterBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingDeadLetterBudgetEngine:
    """Runs the pending dead letter budget steps in order and keeps a trace of each."""

    steps: list[PendingDeadLetterBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingDeadLetterBudget) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PendingDeadLetterBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_dead_letter_budget_engine() -> PendingDeadLetterBudgetEngine:
    return PendingDeadLetterBudgetEngine(
        steps=[TieredPendingDeadLetterBudgetAdjuster(bounds=[761.0, 2540.0, 6387.0, 7136.0], rates=[0.99, 0.87, 1.12, 1.17]), PendingDeadLetterBudgetCostOffsetAdjuster(weight=0.51), RoundingPendingDeadLetterBudgetAdjuster(step=5.0), PercentPendingDeadLetterBudgetAdjuster(percent=2.3), CapPendingDeadLetterBudgetAdjuster(cap=7257.0), NamePendingDeadLetterBudgetAdjuster(factors={"south": 1.24, "north": 1.33})],
        trace=[],
        floor=3.9,
        ceiling=76852.0,
    )


def merge_pending_dead_letter_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_dead_letter_budget(score: float) -> str:
    """Names the band a pending dead letter budget score falls in."""
    if score < 30.5:
        return "low"
    if score < 35.2:
        return "high"
    if score < 67.9:
        return "elevated"
    return "watch"
