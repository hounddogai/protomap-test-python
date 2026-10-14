"""Capped budget plans: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedBudgetPlanStatus(StrEnum):
    """Where a capped budget plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedBudgetPlan:
    """One capped budget plan, with what the planners need to act on it."""

    code: str
    title: str
    created_at: int
    null_ratio: float
    dataset_id: str
    ceiling: float
    region: str
    status: CappedBudgetPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBudgetPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedBudgetPlanStatus) -> bool:
        match self.status:
            case CappedBudgetPlanStatus.IDLE:
                match next_:
                    case CappedBudgetPlanStatus.READY:
                        return True
                return False
            case CappedBudgetPlanStatus.WARMING:
                match next_:
                    case CappedBudgetPlanStatus.DRAINING | CappedBudgetPlanStatus.STOPPED:
                        return True
                return False
            case CappedBudgetPlanStatus.READY:
                match next_:
                    case CappedBudgetPlanStatus.STOPPED:
                        return True
                return False
            case CappedBudgetPlanStatus.DRAINING:
                return next_ == CappedBudgetPlanStatus.STOPPED
        return False

    def move_to(self, next_: CappedBudgetPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped budget plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.null_ratio + self.ceiling, 2)

    def copy(self) -> CappedBudgetPlan:
        return CappedBudgetPlan(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_budget_plan(code: str, title: str) -> CappedBudgetPlan:
    """Starts a capped budget plan in status idle."""
    return CappedBudgetPlan(
        code=code,
        title=title,
        created_at=0,
        null_ratio=0.0,
        dataset_id="",
        ceiling=0.0,
        region="",
        status=CappedBudgetPlanStatus.IDLE,
    )


class CappedBudgetPlanRule(Protocol):
    """A rule a capped budget plan must pass. Check returns its problems, or none."""

    def check(self, item: CappedBudgetPlan) -> list[str]: ...


@dataclass
class CappedBudgetPlanCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CappedBudgetPlan) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class CappedBudgetPlanTitleLengthRule:
    max_length: int

    def check(self, item: CappedBudgetPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBudgetPlanCodeLengthRule:
    max_length: int

    def check(self, item: CappedBudgetPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBudgetPlanRequiredRegionRule:
    message: str

    def check(self, item: CappedBudgetPlan) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedBudgetPlanValidator:
    """Runs every rule of a capped budget plan."""

    rules: list[CappedBudgetPlanRule]

    def validate(self, item: CappedBudgetPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedBudgetPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedBudgetPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_budget_plan_validator() -> CappedBudgetPlanValidator:
    return CappedBudgetPlanValidator(
        rules=[CappedBudgetPlanCeilingRangeRule(min=0.9, max=4668.4), CappedBudgetPlanTitleLengthRule(max_length=255), CappedBudgetPlanCodeLengthRule(max_length=64), CappedBudgetPlanRequiredRegionRule(message="capped budget plan needs a value")],
    )


class CappedBudgetPlanStore(Protocol):
    """Keeps capped budget plans by code."""

    def find(self, code: str) -> CappedBudgetPlan | None: ...

    def save(self, item: CappedBudgetPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBudgetPlan]: ...


@dataclass
class MemoryCappedBudgetPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBudgetPlan]
    order: list[str]

    def find(self, code: str) -> CappedBudgetPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBudgetPlan) -> None:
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

    def list(self) -> list[CappedBudgetPlan]:
        out: list[CappedBudgetPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_budget_plan_store() -> CappedBudgetPlanStore:
    return MemoryCappedBudgetPlanStore(items={}, order=[])


@dataclass
class CachedCappedBudgetPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBudgetPlanStore
    entries: dict[str, CappedBudgetPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBudgetPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBudgetPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBudgetPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBudgetPlan]:
        return self.inner.list()


def new_cached_capped_budget_plan_store(
    inner: MemoryCappedBudgetPlanStore,
    ttl: int,
    clock: Clock,
) -> CappedBudgetPlanStore:
    return CachedCappedBudgetPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedBudgetPlanQuery:
    """Selects capped budget plans. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBudgetPlan) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBudgetPlan]) -> list[CappedBudgetPlan]:
        matched: list[CappedBudgetPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_budget_plans(store: CappedBudgetPlanStore, query: CappedBudgetPlanQuery) -> list[CappedBudgetPlan]:
    return query.apply(store.list())


class CappedBudgetPlanAdjuster(Protocol):
    """One step of the capped budget plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedBudgetPlan, value: float) -> float: ...


@dataclass
class TieredCappedBudgetPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedBudgetPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedBudgetPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedBudgetPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedBudgetPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedBudgetPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionCappedBudgetPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: CappedBudgetPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedBudgetPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedBudgetPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedBudgetPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedBudgetPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedBudgetPlanEngine:
    """Runs the capped budget plan steps in order and keeps a trace of each."""

    steps: list[CappedBudgetPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedBudgetPlan) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[CappedBudgetPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_budget_plan_engine(flags: Registry) -> CappedBudgetPlanEngine:
    return CappedBudgetPlanEngine(
        steps=[TieredCappedBudgetPlanAdjuster(bounds=[1865.0, 7872.0, 8296.0], rates=[0.89, 1.05, 0.95]), PercentCappedBudgetPlanAdjuster(percent=16.8), CapCappedBudgetPlanAdjuster(cap=43869.0), RegionCappedBudgetPlanAdjuster(factors={"east": 0.88, "west": 1.31, "north": 1.0}), FlaggedCappedBudgetPlanAdjuster(flags=flags, flag="capped-budget-plan-weighted", percent=-8.3), MinimumCappedBudgetPlanAdjuster(minimum=16.5)],
        trace=[],
        floor=1.4,
        ceiling=28772.8,
    )


@dataclass
class CappedBudgetPlanView:
    """How screens and exports show a capped budget plan."""

    code_text: str
    title: str
    created_at: str
    null_ratio: str
    dataset_id: str
    ceiling: str
    region: str
    status_label: str


def to_capped_budget_plan_view(item: CappedBudgetPlan) -> CappedBudgetPlanView:
    return CappedBudgetPlanView(
        code_text=item.code,
        title=item.title,
        created_at=str(item.created_at),
        null_ratio=format(item.null_ratio, ".2f"),
        dataset_id=item.dataset_id,
        ceiling=format(item.ceiling, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_capped_budget_plan_views(items: list[CappedBudgetPlan]) -> list[CappedBudgetPlanView]:
    views: list[CappedBudgetPlanView] = []
    for item in items:
        views.append(to_capped_budget_plan_view(item))
    return views


def sum_capped_budget_plan_view(view: CappedBudgetPlanView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_null_ratio = float(view.null_ratio)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_created_at) + parsed_null_ratio + parsed_ceiling


def normalize_capped_budget_plan_code(code: str) -> str:
    """Puts a capped budget plan code in its canonical CBP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CBP-"):
        return clean
    return f"CBP-{clean.replace(' ', '-')}"


def classify_capped_budget_plan(score: float) -> str:
    """Names the band a capped budget plan score falls in."""
    if score < 12.1:
        return "minimal"
    if score < 14.7:
        return "watch"
    if score < 28.0:
        return "ok"
    if score < 86.1:
        return "elevated"
    return "high"


def capped_budget_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
