"""Legacy dimension plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyDimensionPlanStatus(StrEnum):
    """Where a legacy dimension plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyDimensionPlan:
    """A legacy dimension plan as the dimension team keeps it."""

    code: str
    label: str
    budget: float
    ends_at: int
    priority: int
    model_id: str
    amount: float
    status: LegacyDimensionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDimensionPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyDimensionPlanStatus) -> bool:
        match self.status:
            case LegacyDimensionPlanStatus.NEW:
                return next_ == LegacyDimensionPlanStatus.RUNNING or next_ == LegacyDimensionPlanStatus.FAILED
            case LegacyDimensionPlanStatus.QUEUED:
                match next_:
                    case LegacyDimensionPlanStatus.RUNNING | LegacyDimensionPlanStatus.FAILED:
                        return True
                return False
            case LegacyDimensionPlanStatus.RUNNING:
                match next_:
                    case LegacyDimensionPlanStatus.DONE:
                        return True
                return False
            case LegacyDimensionPlanStatus.DONE:
                match next_:
                    case LegacyDimensionPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDimensionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dimension plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(self.budget * float(self.priority), 2)

    def copy(self) -> LegacyDimensionPlan:
        return LegacyDimensionPlan(
            code=self.code,
            label=self.label,
            budget=self.budget,
            ends_at=self.ends_at,
            priority=self.priority,
            model_id=self.model_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_dimension_plan(code: str, label: str) -> LegacyDimensionPlan:
    """Starts a legacy dimension plan in status new."""
    return LegacyDimensionPlan(
        code=code,
        label=label,
        budget=0.0,
        ends_at=0,
        priority=0,
        model_id="",
        amount=0.0,
        status=LegacyDimensionPlanStatus.NEW,
    )


class LegacyDimensionPlanRule(Protocol):
    """A rule a legacy dimension plan must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDimensionPlan) -> list[str]: ...


@dataclass
class LegacyDimensionPlanRequiredModelIdRule:
    message: str

    def check(self, item: LegacyDimensionPlan) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDimensionPlanAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: LegacyDimensionPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is not allowed"]
        return []


@dataclass
class LegacyDimensionPlanCodeLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionPlanRequiredCodeRule:
    message: str

    def check(self, item: LegacyDimensionPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDimensionPlanValidator:
    """Runs every rule of a legacy dimension plan."""

    rules: list[LegacyDimensionPlanRule]

    def validate(self, item: LegacyDimensionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDimensionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDimensionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dimension_plan_validator() -> LegacyDimensionPlanValidator:
    return LegacyDimensionPlanValidator(
        rules=[LegacyDimensionPlanRequiredModelIdRule(message="legacy dimension plan needs an entry"), LegacyDimensionPlanAllowedModelIdRule(allowed=["global", "manual", "strict"]), LegacyDimensionPlanCodeLengthRule(max_length=3600), LegacyDimensionPlanRequiredCodeRule(message="legacy dimension plan needs an entry")],
    )


class LegacyDimensionPlanStore(Protocol):
    """Keeps legacy dimension plans by code."""

    def find(self, code: str) -> LegacyDimensionPlan | None: ...

    def save(self, item: LegacyDimensionPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDimensionPlan]: ...


@dataclass
class MemoryLegacyDimensionPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDimensionPlan]
    order: list[str]

    def find(self, code: str) -> LegacyDimensionPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDimensionPlan) -> None:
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

    def list(self) -> list[LegacyDimensionPlan]:
        out: list[LegacyDimensionPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dimension_plan_store() -> LegacyDimensionPlanStore:
    return MemoryLegacyDimensionPlanStore(items={}, order=[])


@dataclass
class CachedLegacyDimensionPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDimensionPlanStore
    entries: dict[str, LegacyDimensionPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDimensionPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDimensionPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDimensionPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDimensionPlan]:
        return self.inner.list()


def new_cached_legacy_dimension_plan_store(
    inner: MemoryLegacyDimensionPlanStore,
    ttl: int,
    clock: Clock,
) -> LegacyDimensionPlanStore:
    return CachedLegacyDimensionPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDimensionPlanQuery:
    """Selects legacy dimension plans. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDimensionPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDimensionPlan]) -> list[LegacyDimensionPlan]:
        matched: list[LegacyDimensionPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dimension_plans(
    store: LegacyDimensionPlanStore,
    query: LegacyDimensionPlanQuery,
) -> list[LegacyDimensionPlan]:
    return query.apply(store.list())


class LegacyDimensionPlanStep(Protocol):
    """One step of the legacy dimension plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDimensionPlan, value: float) -> float: ...


@dataclass
class CapLegacyDimensionPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyDimensionPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyDimensionPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyDimensionPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyDimensionPlanPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: LegacyDimensionPlan, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class RoundingLegacyDimensionPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDimensionPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyDimensionPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDimensionPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyDimensionPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDimensionPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyDimensionPlanEngine:
    """Runs the legacy dimension plan steps in order and keeps a trace of each."""

    steps: list[LegacyDimensionPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyDimensionPlan) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyDimensionPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_dimension_plan_engine(flags: Registry) -> LegacyDimensionPlanEngine:
    return LegacyDimensionPlanEngine(
        steps=[CapLegacyDimensionPlanAdjuster(cap=10072.0), PercentLegacyDimensionPlanAdjuster(percent=14.5), LegacyDimensionPlanPriorityOffsetAdjuster(weight=1.67), RoundingLegacyDimensionPlanAdjuster(step=0.05), FlaggedLegacyDimensionPlanAdjuster(flags=flags, flag="legacy-dimension-plan-seasonal", percent=-2.2), TieredLegacyDimensionPlanAdjuster(bounds=[1280.0, 4349.0, 4795.0, 9143.0], rates=[1.02, 1.17, 1.17, 1.16])],
        trace=[],
        floor=4.9,
        ceiling=9913.8,
    )


@dataclass
class LegacyDimensionPlanView:
    """How screens and exports show a legacy dimension plan."""

    code: str
    label_text: str
    budget: str
    ends_at: str
    priority: str
    model_id: str
    amount: str
    status_label: str


def to_legacy_dimension_plan_view(item: LegacyDimensionPlan) -> LegacyDimensionPlanView:
    return LegacyDimensionPlanView(
        code=item.code,
        label_text=truncate(item.label, 64),
        budget=format(item.budget, ".2f"),
        ends_at=str(item.ends_at),
        priority=str(item.priority),
        model_id=truncate(item.model_id, 40),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dimension_plan_views(items: list[LegacyDimensionPlan]) -> list[LegacyDimensionPlanView]:
    views: list[LegacyDimensionPlanView] = []
    for item in items:
        views.append(to_legacy_dimension_plan_view(item))
    return views


def sum_legacy_dimension_plan_view(view: LegacyDimensionPlanView) -> float:
    parsed_budget = float(view.budget)
    parsed_ends_at = int(view.ends_at)
    parsed_priority = int(view.priority)
    return parsed_budget + float(parsed_ends_at) + float(parsed_priority)


@dataclass
class LegacyDimensionPlanService:
    """Moves legacy dimension plans through their life cycle and keeps a journal of what it did."""

    store: LegacyDimensionPlanStore
    validator: LegacyDimensionPlanValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDimensionPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDimensionPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDimensionPlanStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension plan {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_dimension_plan_service(
    store: LegacyDimensionPlanStore,
    clock: Clock,
    flags: Registry,
) -> LegacyDimensionPlanService:
    return LegacyDimensionPlanService(
        store=store,
        validator=default_legacy_dimension_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_dimension_plan_engine(flags),
    )


def legacy_dimension_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52561.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52561.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_dimension_plan_code(code: str) -> str:
    """Puts a legacy dimension plan code in its canonical LDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDP-"):
        return clean
    return f"LDP-{clean.replace(' ', '-')}"


def legacy_dimension_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
