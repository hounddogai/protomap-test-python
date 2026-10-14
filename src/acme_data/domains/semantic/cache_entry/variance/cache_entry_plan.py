"""Cache entry plans: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.request.pending_query_plan_agreement import (
    PendingQueryPlanAgreement,
    classify_pending_query_plan_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CacheEntryPlanStatus(StrEnum):
    """Where a cache entry plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CacheEntryPlan:
    """One cache entry plan, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    cost: float
    margin: float
    segment: str
    country: str
    unit: str
    status: CacheEntryPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryPlanStatus) -> bool:
        match self.status:
            case CacheEntryPlanStatus.PLANNED:
                match next_:
                    case CacheEntryPlanStatus.COMPLETED:
                        return True
                return False
            case CacheEntryPlanStatus.SCHEDULED:
                return next_ == CacheEntryPlanStatus.COMPLETED or next_ == CacheEntryPlanStatus.CANCELLED
            case CacheEntryPlanStatus.IN_PROGRESS:
                match next_:
                    case CacheEntryPlanStatus.COMPLETED:
                        return True
                return False
            case CacheEntryPlanStatus.COMPLETED:
                return next_ == CacheEntryPlanStatus.CANCELLED
        return False

    def move_to(self, next_: CacheEntryPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(float(self.freshness_hours) + self.cost, 2)

    def copy(self) -> CacheEntryPlan:
        return CacheEntryPlan(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            cost=self.cost,
            margin=self.margin,
            segment=self.segment,
            country=self.country,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cache_entry_plan(code: str, name: str) -> CacheEntryPlan:
    """Starts a cache entry plan in status planned."""
    return CacheEntryPlan(
        code=code,
        name=name,
        freshness_hours=0,
        cost=0.0,
        margin=0.0,
        segment="",
        country="",
        unit="",
        status=CacheEntryPlanStatus.PLANNED,
    )


class CacheEntryPlanRule(Protocol):
    """A rule a cache entry plan must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryPlan) -> list[str]: ...


@dataclass
class CacheEntryPlanRequiredSegmentRule:
    message: str

    def check(self, item: CacheEntryPlan) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryPlanFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryPlan) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryPlanMarginRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryPlan) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryPlanRequiredCountryRule:
    message: str

    def check(self, item: CacheEntryPlan) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryPlanRequiredNameRule:
    message: str

    def check(self, item: CacheEntryPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryPlanNameLengthRule:
    max_length: int

    def check(self, item: CacheEntryPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryPlanValidator:
    """Runs every rule of a cache entry plan."""

    rules: list[CacheEntryPlanRule]

    def validate(self, item: CacheEntryPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_plan_validator() -> CacheEntryPlanValidator:
    return CacheEntryPlanValidator(
        rules=[CacheEntryPlanRequiredSegmentRule(message="cache entry plan needs a value"), CacheEntryPlanFreshnessHoursRangeRule(min=64, max=3600), CacheEntryPlanMarginRangeRule(min=9.5, max=3930.1), CacheEntryPlanRequiredCountryRule(message="cache entry plan needs an entry"), CacheEntryPlanRequiredNameRule(message="cache entry plan needs an entry"), CacheEntryPlanNameLengthRule(max_length=80)],
    )


class CacheEntryPlanStore(Protocol):
    """Keeps cache entry plans by code."""

    def find(self, code: str) -> CacheEntryPlan | None: ...

    def save(self, item: CacheEntryPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryPlan]: ...


@dataclass
class MemoryCacheEntryPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryPlan]
    order: list[str]

    def find(self, code: str) -> CacheEntryPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryPlan) -> None:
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

    def list(self) -> list[CacheEntryPlan]:
        out: list[CacheEntryPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_plan_store() -> CacheEntryPlanStore:
    return MemoryCacheEntryPlanStore(items={}, order=[])


@dataclass
class CachedCacheEntryPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryPlanStore
    entries: dict[str, CacheEntryPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryPlan]:
        return self.inner.list()


def new_cached_cache_entry_plan_store(
    inner: MemoryCacheEntryPlanStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryPlanStore:
    return CachedCacheEntryPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryPlanQuery:
    """Selects cache entry plans. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryPlan) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryPlan]) -> list[CacheEntryPlan]:
        matched: list[CacheEntryPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_plans(store: CacheEntryPlanStore, query: CacheEntryPlanQuery) -> list[CacheEntryPlan]:
    return query.apply(store.list())


class CacheEntryPlanModifier(Protocol):
    """One step of the cache entry plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryPlan, value: float) -> float: ...


@dataclass
class CacheEntryPlanCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: CacheEntryPlan, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class MinimumCacheEntryPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCacheEntryPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCacheEntryPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryPlanEngine:
    """Runs the cache entry plan steps in order and keeps a trace of each."""

    steps: list[CacheEntryPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CacheEntryPlan) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CacheEntryPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cache_entry_plan_engine(flags: Registry) -> CacheEntryPlanEngine:
    return CacheEntryPlanEngine(
        steps=[CacheEntryPlanCostOffsetAdjuster(weight=1.69), MinimumCacheEntryPlanAdjuster(minimum=40.1), FlaggedCacheEntryPlanAdjuster(flags=flags, flag="cache-entry-plan-adaptive", percent=-9.3), PercentCacheEntryPlanAdjuster(percent=10.9), CapCacheEntryPlanAdjuster(cap=40203.0)],
        trace=[],
        floor=4.4,
        ceiling=95363.1,
    )


@dataclass
class CacheEntryPlanView:
    """How screens and exports show a cache entry plan."""

    code_text: str
    name: str
    freshness_hours: str
    cost_text: str
    margin_text: str
    segment: str
    country_text: str
    unit_text: str
    status_label: str


def to_cache_entry_plan_view(item: CacheEntryPlan) -> CacheEntryPlanView:
    return CacheEntryPlanView(
        code_text=item.code,
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        cost_text=format(item.cost, ".2f"),
        margin_text=format(item.margin, ".2f"),
        segment=truncate(item.segment, 120),
        country_text=item.country,
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_plan_views(items: list[CacheEntryPlan]) -> list[CacheEntryPlanView]:
    views: list[CacheEntryPlanView] = []
    for item in items:
        views.append(to_cache_entry_plan_view(item))
    return views


def sum_cache_entry_plan_view(view: CacheEntryPlanView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_cost = float(view.cost_text)
    parsed_margin = float(view.margin_text)
    return float(parsed_freshness_hours) + parsed_cost + parsed_margin


def probe_cache_entry_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cache_entry_plan(score: float) -> str:
    """Names the band a cache entry plan score falls in."""
    if score < 24.7:
        return "elevated"
    if score < 31.0:
        return "high"
    if score < 99.1:
        return "ok"
    return "watch"


def cache_entry_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def cache_entry_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40327.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40327.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_query_plan_agreements_for_plan(items: list[PendingQueryPlanAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cache_entry_plans_from_agreement(items: list[PendingQueryPlanAgreement]) -> list[CacheEntryPlan]:
    out: list[CacheEntryPlan] = []
    for item in items:
        derived = new_cache_entry_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_cache_entry_plan(item: CacheEntryPlan) -> str:
    return classify_pending_query_plan_agreement(item.effective_value())
