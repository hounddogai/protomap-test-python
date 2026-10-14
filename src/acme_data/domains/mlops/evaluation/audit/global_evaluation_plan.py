"""Global evaluation plans: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalEvaluationPlanStatus(StrEnum):
    """Where a global evaluation plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalEvaluationPlan:
    """One global evaluation plan, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    budget: float
    rate: float
    floor_value: float
    discount: float
    title: str
    status: GlobalEvaluationPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalEvaluationPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalEvaluationPlanStatus) -> bool:
        match self.status:
            case GlobalEvaluationPlanStatus.REQUESTED:
                match next_:
                    case GlobalEvaluationPlanStatus.EXPIRED:
                        return True
                return False
            case GlobalEvaluationPlanStatus.GRANTED:
                return next_ == GlobalEvaluationPlanStatus.REVOKED or next_ == GlobalEvaluationPlanStatus.EXPIRED
            case GlobalEvaluationPlanStatus.REVOKED:
                match next_:
                    case GlobalEvaluationPlanStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalEvaluationPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global evaluation plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(self.discount + self.rate, 2)

    def copy(self) -> GlobalEvaluationPlan:
        return GlobalEvaluationPlan(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            budget=self.budget,
            rate=self.rate,
            floor_value=self.floor_value,
            discount=self.discount,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_evaluation_plan(code: str, label: str) -> GlobalEvaluationPlan:
    """Starts a global evaluation plan in status requested."""
    return GlobalEvaluationPlan(
        code=code,
        label=label,
        starts_at=0,
        budget=0.0,
        rate=0.0,
        floor_value=0.0,
        discount=0.0,
        title="",
        status=GlobalEvaluationPlanStatus.REQUESTED,
    )


class GlobalEvaluationPlanRule(Protocol):
    """A rule a global evaluation plan must pass. Check returns its problems, or none."""

    def check(self, item: GlobalEvaluationPlan) -> list[str]: ...


@dataclass
class GlobalEvaluationPlanRequiredLabelRule:
    message: str

    def check(self, item: GlobalEvaluationPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationPlanBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlobalEvaluationPlan) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalEvaluationPlanAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalEvaluationPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class GlobalEvaluationPlanRequiredCodeRule:
    message: str

    def check(self, item: GlobalEvaluationPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationPlanStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalEvaluationPlan) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class GlobalEvaluationPlanFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlobalEvaluationPlan) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class GlobalEvaluationPlanValidator:
    """Runs every rule of a global evaluation plan."""

    rules: list[GlobalEvaluationPlanRule]

    def validate(self, item: GlobalEvaluationPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalEvaluationPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalEvaluationPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_evaluation_plan_validator() -> GlobalEvaluationPlanValidator:
    return GlobalEvaluationPlanValidator(
        rules=[GlobalEvaluationPlanRequiredLabelRule(message="global evaluation plan needs this field"), GlobalEvaluationPlanBudgetRangeRule(min=3.0, max=4917.7), GlobalEvaluationPlanAllowedLabelRule(allowed=["regional", "lenient", "seasonal"]), GlobalEvaluationPlanRequiredCodeRule(message="global evaluation plan needs an entry"), GlobalEvaluationPlanStartsAtRangeRule(min=80, max=80), GlobalEvaluationPlanFloorValueRangeRule(min=6.3, max=2850.5)],
    )


class GlobalEvaluationPlanStore(Protocol):
    """Keeps global evaluation plans by code."""

    def find(self, code: str) -> GlobalEvaluationPlan | None: ...

    def save(self, item: GlobalEvaluationPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalEvaluationPlan]: ...


@dataclass
class MemoryGlobalEvaluationPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalEvaluationPlan]
    order: list[str]

    def find(self, code: str) -> GlobalEvaluationPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalEvaluationPlan) -> None:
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

    def list(self) -> list[GlobalEvaluationPlan]:
        out: list[GlobalEvaluationPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_evaluation_plan_store() -> GlobalEvaluationPlanStore:
    return MemoryGlobalEvaluationPlanStore(items={}, order=[])


@dataclass
class CachedGlobalEvaluationPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalEvaluationPlanStore
    entries: dict[str, GlobalEvaluationPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalEvaluationPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalEvaluationPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalEvaluationPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalEvaluationPlan]:
        return self.inner.list()


def new_cached_global_evaluation_plan_store(
    inner: MemoryGlobalEvaluationPlanStore,
    ttl: int,
    clock: Clock,
) -> GlobalEvaluationPlanStore:
    return CachedGlobalEvaluationPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalEvaluationPlanQuery:
    """Selects global evaluation plans. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalEvaluationPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalEvaluationPlan]) -> list[GlobalEvaluationPlan]:
        matched: list[GlobalEvaluationPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_evaluation_plans(
    store: GlobalEvaluationPlanStore,
    query: GlobalEvaluationPlanQuery,
) -> list[GlobalEvaluationPlan]:
    return query.apply(store.list())


class GlobalEvaluationPlanModifier(Protocol):
    """One step of the global evaluation plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalEvaluationPlan, value: float) -> float: ...


@dataclass
class RoundingGlobalEvaluationPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalEvaluationPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalEvaluationPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalEvaluationPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalEvaluationPlanDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: GlobalEvaluationPlan, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class MinimumGlobalEvaluationPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalEvaluationPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalEvaluationPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalEvaluationPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalEvaluationPlanEngine:
    """Runs the global evaluation plan steps in order and keeps a trace of each."""

    steps: list[GlobalEvaluationPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalEvaluationPlan) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[GlobalEvaluationPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_evaluation_plan_engine(flags: Registry) -> GlobalEvaluationPlanEngine:
    return GlobalEvaluationPlanEngine(
        steps=[RoundingGlobalEvaluationPlanAdjuster(step=1.0), TieredGlobalEvaluationPlanAdjuster(bounds=[2537.0, 4211.0], rates=[0.97, 1.01]), GlobalEvaluationPlanDiscountOffsetAdjuster(weight=0.94), MinimumGlobalEvaluationPlanAdjuster(minimum=4.1), FlaggedGlobalEvaluationPlanAdjuster(flags=flags, flag="global-evaluation-plan-rolling", percent=-9.4)],
        trace=[],
        floor=2.2,
        ceiling=90568.7,
    )


@dataclass
class GlobalEvaluationPlanReport:
    """Totals of global evaluation plans by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_evaluation_plan_report(
    title: str,
    items: list[GlobalEvaluationPlan],
    clock: Clock,
) -> GlobalEvaluationPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalEvaluationPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalEvaluationPlanManager:
    """Moves global evaluation plans through their life cycle and keeps a journal of what it did."""

    store: GlobalEvaluationPlanStore
    validator: GlobalEvaluationPlanValidator
    clock: Clock
    journal: list[str]
    engine: GlobalEvaluationPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalEvaluationPlanStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalEvaluationPlanStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation plan {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_evaluation_plan_manager(
    store: GlobalEvaluationPlanStore,
    clock: Clock,
    flags: Registry,
) -> GlobalEvaluationPlanManager:
    return GlobalEvaluationPlanManager(
        store=store,
        validator=default_global_evaluation_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_global_evaluation_plan_engine(flags),
    )


def global_evaluation_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83306.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83306.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_evaluation_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_global_evaluation_plan_code(code: str) -> str:
    """Puts a global evaluation plan code in its canonical GEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEP-"):
        return clean
    return f"GEP-{clean.replace(' ', '-')}"
