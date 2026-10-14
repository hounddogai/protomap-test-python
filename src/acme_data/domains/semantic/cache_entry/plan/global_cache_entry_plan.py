"""Global cache entry plans: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalCacheEntryPlanStatus(StrEnum):
    """Where a global cache entry plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalCacheEntryPlan:
    """The record of a global cache entry plan and its current status."""

    code: str
    label: str
    approved: bool
    amount: float
    budget: float
    cost: float
    status: GlobalCacheEntryPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCacheEntryPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalCacheEntryPlanStatus) -> bool:
        match self.status:
            case GlobalCacheEntryPlanStatus.PROPOSED:
                return next_ == GlobalCacheEntryPlanStatus.WITHDRAWN
            case GlobalCacheEntryPlanStatus.APPROVED:
                return next_ == GlobalCacheEntryPlanStatus.REJECTED or next_ == GlobalCacheEntryPlanStatus.WITHDRAWN
            case GlobalCacheEntryPlanStatus.REJECTED:
                match next_:
                    case GlobalCacheEntryPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCacheEntryPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cache entry plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global cache entry plan'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.amount - self.cost, 2)

    def copy(self) -> GlobalCacheEntryPlan:
        return GlobalCacheEntryPlan(
            code=self.code,
            label=self.label,
            approved=self.approved,
            amount=self.amount,
            budget=self.budget,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_cache_entry_plan(code: str, label: str) -> GlobalCacheEntryPlan:
    """Starts a global cache entry plan in status proposed."""
    return GlobalCacheEntryPlan(
        code=code,
        label=label,
        approved=False,
        amount=0.0,
        budget=0.0,
        cost=0.0,
        status=GlobalCacheEntryPlanStatus.PROPOSED,
    )


class GlobalCacheEntryPlanRule(Protocol):
    """A rule a global cache entry plan must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCacheEntryPlan) -> list[str]: ...


@dataclass
class GlobalCacheEntryPlanAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalCacheEntryPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class GlobalCacheEntryPlanCostRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCacheEntryPlan) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCacheEntryPlanBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCacheEntryPlan) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class GlobalCacheEntryPlanCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCacheEntryPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCacheEntryPlanValidator:
    """Runs every rule of a global cache entry plan."""

    rules: list[GlobalCacheEntryPlanRule]

    def validate(self, item: GlobalCacheEntryPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCacheEntryPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCacheEntryPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cache_entry_plan_validator() -> GlobalCacheEntryPlanValidator:
    return GlobalCacheEntryPlanValidator(
        rules=[GlobalCacheEntryPlanAllowedLabelRule(allowed=["seasonal"]), GlobalCacheEntryPlanCostRangeRule(min=9.1, max=3117.7), GlobalCacheEntryPlanBudgetRangeRule(min=4.6, max=72.8), GlobalCacheEntryPlanCodeLengthRule(max_length=255)],
    )


class GlobalCacheEntryPlanStore(Protocol):
    """Keeps global cache entry plans by code."""

    def find(self, code: str) -> GlobalCacheEntryPlan | None: ...

    def save(self, item: GlobalCacheEntryPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCacheEntryPlan]: ...


@dataclass
class MemoryGlobalCacheEntryPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCacheEntryPlan]
    order: list[str]

    def find(self, code: str) -> GlobalCacheEntryPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCacheEntryPlan) -> None:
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

    def list(self) -> list[GlobalCacheEntryPlan]:
        out: list[GlobalCacheEntryPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cache_entry_plan_store() -> GlobalCacheEntryPlanStore:
    return MemoryGlobalCacheEntryPlanStore(items={}, order=[])


@dataclass
class CachedGlobalCacheEntryPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCacheEntryPlanStore
    entries: dict[str, GlobalCacheEntryPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCacheEntryPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCacheEntryPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCacheEntryPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCacheEntryPlan]:
        return self.inner.list()


def new_cached_global_cache_entry_plan_store(
    inner: MemoryGlobalCacheEntryPlanStore,
    ttl: int,
    clock: Clock,
) -> GlobalCacheEntryPlanStore:
    return CachedGlobalCacheEntryPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCacheEntryPlanQuery:
    """Selects global cache entry plans. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCacheEntryPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCacheEntryPlan]) -> list[GlobalCacheEntryPlan]:
        matched: list[GlobalCacheEntryPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cache_entry_plans(
    store: GlobalCacheEntryPlanStore,
    query: GlobalCacheEntryPlanQuery,
) -> list[GlobalCacheEntryPlan]:
    return query.apply(store.list())


class GlobalCacheEntryPlanAdjuster(Protocol):
    """One step of the global cache entry plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCacheEntryPlan, value: float) -> float: ...


@dataclass
class FlaggedGlobalCacheEntryPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCacheEntryPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelGlobalCacheEntryPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalCacheEntryPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalCacheEntryPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCacheEntryPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalCacheEntryPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCacheEntryPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalCacheEntryPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCacheEntryPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalCacheEntryPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCacheEntryPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalCacheEntryPlanEngine:
    """Runs the global cache entry plan steps in order and keeps a trace of each."""

    steps: list[GlobalCacheEntryPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalCacheEntryPlan) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[GlobalCacheEntryPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_cache_entry_plan_engine(flags: Registry) -> GlobalCacheEntryPlanEngine:
    return GlobalCacheEntryPlanEngine(
        steps=[FlaggedGlobalCacheEntryPlanAdjuster(flags=flags, flag="global-cache-entry-plan-adaptive", percent=2.6), LabelGlobalCacheEntryPlanAdjuster(factors={"south": 0.85, "north": 0.97, "east": 1.3}), PercentGlobalCacheEntryPlanAdjuster(percent=-3.7), RoundingGlobalCacheEntryPlanAdjuster(step=0.05), CapGlobalCacheEntryPlanAdjuster(cap=23275.0), TieredGlobalCacheEntryPlanAdjuster(bounds=[4758.0, 5704.0, 6222.0, 9112.0], rates=[0.91, 1.02, 0.94, 1.07])],
        trace=[],
        floor=4.9,
        ceiling=56458.5,
    )


@dataclass
class GlobalCacheEntryPlanView:
    """How screens and exports show a global cache entry plan."""

    code: str
    label: str
    approved: str
    amount: str
    budget: str
    cost: str
    status_label: str


def to_global_cache_entry_plan_view(item: GlobalCacheEntryPlan) -> GlobalCacheEntryPlanView:
    return GlobalCacheEntryPlanView(
        code=item.code,
        label=item.label,
        approved=f"{item.approved}",
        amount=format(item.amount, ".2f"),
        budget=format(item.budget, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_cache_entry_plan_views(items: list[GlobalCacheEntryPlan]) -> list[GlobalCacheEntryPlanView]:
    views: list[GlobalCacheEntryPlanView] = []
    for item in items:
        views.append(to_global_cache_entry_plan_view(item))
    return views


def sum_global_cache_entry_plan_view(view: GlobalCacheEntryPlanView) -> float:
    parsed_amount = float(view.amount)
    parsed_budget = float(view.budget)
    parsed_cost = float(view.cost)
    return parsed_amount + parsed_budget + parsed_cost


def normalize_global_cache_entry_plan_code(code: str) -> str:
    """Puts a global cache entry plan code in its canonical GCEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCEP-"):
        return clean
    return f"GCEP-{clean.replace(' ', '-')}"


def global_cache_entry_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_global_cache_entry_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-cache-entry-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def global_cache_entry_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
