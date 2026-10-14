"""Dead letter budgets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class DeadLetterBudgetStatus(StrEnum):
    """Where a dead letter budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeadLetterBudget:
    """The record of a dead letter budget and its current status."""

    code: str
    label: str
    schema_version: int
    summary: str
    active: bool
    external_ref: str
    quantity: int
    null_ratio: float
    threshold: float
    status: DeadLetterBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterBudgetStatus) -> bool:
        match self.status:
            case DeadLetterBudgetStatus.DRAFT:
                match next_:
                    case DeadLetterBudgetStatus.SUSPENDED | DeadLetterBudgetStatus.CLOSED:
                        return True
                return False
            case DeadLetterBudgetStatus.PENDING:
                match next_:
                    case DeadLetterBudgetStatus.CLOSED:
                        return True
                return False
            case DeadLetterBudgetStatus.ACTIVE:
                return next_ == DeadLetterBudgetStatus.SUSPENDED
            case DeadLetterBudgetStatus.SUSPENDED:
                match next_:
                    case DeadLetterBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(self.null_ratio + float(self.quantity), 2)

    def copy(self) -> DeadLetterBudget:
        return DeadLetterBudget(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            summary=self.summary,
            active=self.active,
            external_ref=self.external_ref,
            quantity=self.quantity,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dead_letter_budget(code: str, label: str) -> DeadLetterBudget:
    """Starts a dead letter budget in status draft."""
    return DeadLetterBudget(
        code=code,
        label=label,
        schema_version=0,
        summary="",
        active=False,
        external_ref="",
        quantity=0,
        null_ratio=0.0,
        threshold=0.0,
        status=DeadLetterBudgetStatus.DRAFT,
    )


class DeadLetterBudgetRule(Protocol):
    """A rule a dead letter budget must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterBudget) -> list[str]: ...


@dataclass
class DeadLetterBudgetQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterBudget) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterBudgetNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterBudget) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterBudgetRequiredExternalRefRule:
    message: str

    def check(self, item: DeadLetterBudget) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterBudgetThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterBudget) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterBudgetValidator:
    """Runs every rule of a dead letter budget."""

    rules: list[DeadLetterBudgetRule]

    def validate(self, item: DeadLetterBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_budget_validator() -> DeadLetterBudgetValidator:
    return DeadLetterBudgetValidator(
        rules=[DeadLetterBudgetQuantityRangeRule(min=16, max=86400), DeadLetterBudgetNullRatioRangeRule(min=8.3, max=1290.4), DeadLetterBudgetRequiredExternalRefRule(message="dead letter budget needs an entry"), DeadLetterBudgetThresholdRangeRule(min=6.6, max=940.8)],
    )


class DeadLetterBudgetStore(Protocol):
    """Keeps dead letter budgets by code."""

    def find(self, code: str) -> DeadLetterBudget | None: ...

    def save(self, item: DeadLetterBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterBudget]: ...


@dataclass
class MemoryDeadLetterBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterBudget]
    order: list[str]

    def find(self, code: str) -> DeadLetterBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterBudget) -> None:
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

    def list(self) -> list[DeadLetterBudget]:
        out: list[DeadLetterBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_budget_store() -> DeadLetterBudgetStore:
    return MemoryDeadLetterBudgetStore(items={}, order=[])


@dataclass
class CachedDeadLetterBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterBudgetStore
    entries: dict[str, DeadLetterBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterBudget]:
        return self.inner.list()


def new_cached_dead_letter_budget_store(
    inner: MemoryDeadLetterBudgetStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterBudgetStore:
    return CachedDeadLetterBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterBudgetQuery:
    """Selects dead letter budgets. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterBudget]) -> list[DeadLetterBudget]:
        matched: list[DeadLetterBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_budgets(store: DeadLetterBudgetStore, query: DeadLetterBudgetQuery) -> list[DeadLetterBudget]:
    return query.apply(store.list())


class DeadLetterBudgetModifier(Protocol):
    """One step of the dead letter budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterBudget, value: float) -> float: ...


@dataclass
class FlaggedDeadLetterBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterBudgetNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: DeadLetterBudget, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingDeadLetterBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDeadLetterBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelDeadLetterBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DeadLetterBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDeadLetterBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterBudgetEngine:
    """Runs the dead letter budget steps in order and keeps a trace of each."""

    steps: list[DeadLetterBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterBudget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_budget_engine(flags: Registry) -> DeadLetterBudgetEngine:
    return DeadLetterBudgetEngine(
        steps=[FlaggedDeadLetterBudgetAdjuster(flags=flags, flag="dead-letter-budget-global", percent=-8.5), DeadLetterBudgetNullRatioOffsetAdjuster(weight=0.41), RoundingDeadLetterBudgetAdjuster(step=0.5), CapDeadLetterBudgetAdjuster(cap=12028.0), LabelDeadLetterBudgetAdjuster(factors={"retail": 1.15, "online": 1.27}), PercentDeadLetterBudgetAdjuster(percent=-0.3)],
        trace=[],
        floor=1.7,
        ceiling=63328.6,
    )


@dataclass
class DeadLetterBudgetService:
    """Moves dead letter budgets through their life cycle and keeps a journal of what it did."""

    store: DeadLetterBudgetStore
    validator: DeadLetterBudgetValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter budget {code} not found")
        result = self.engine.price(item)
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


def new_dead_letter_budget_service(
    store: DeadLetterBudgetStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterBudgetService:
    return DeadLetterBudgetService(
        store=store,
        validator=default_dead_letter_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_budget_engine(flags),
    )


def dead_letter_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dead_letter_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
