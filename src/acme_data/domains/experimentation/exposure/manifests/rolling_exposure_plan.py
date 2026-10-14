"""Rolling exposure plans: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.seasonal_exposure_template.fallback_exposure_score import (
    FallbackExposureScore,
    fallback_exposure_score_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RollingExposurePlanStatus(StrEnum):
    """Where a rolling exposure plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingExposurePlan:
    """One rolling exposure plan, with what the planners need to act on it."""

    code: str
    label: str
    currency: str
    name: str
    batch_size: int
    category: str
    pinned: bool
    model_id: str
    duration_minutes: int
    weight: float
    budget: float
    status: RollingExposurePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExposurePlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingExposurePlanStatus) -> bool:
        match self.status:
            case RollingExposurePlanStatus.CREATED:
                match next_:
                    case RollingExposurePlanStatus.VALIDATED | RollingExposurePlanStatus.RETIRED:
                        return True
                return False
            case RollingExposurePlanStatus.VALIDATED:
                match next_:
                    case RollingExposurePlanStatus.PUBLISHED:
                        return True
                return False
            case RollingExposurePlanStatus.PUBLISHED:
                return next_ == RollingExposurePlanStatus.RETIRED
        return False

    def move_to(self, next_: RollingExposurePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling exposure plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(self.budget + float(self.duration_minutes), 2)

    def copy(self) -> RollingExposurePlan:
        return RollingExposurePlan(
            code=self.code,
            label=self.label,
            currency=self.currency,
            name=self.name,
            batch_size=self.batch_size,
            category=self.category,
            pinned=self.pinned,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            weight=self.weight,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_exposure_plan(code: str, label: str) -> RollingExposurePlan:
    """Starts a rolling exposure plan in status created."""
    return RollingExposurePlan(
        code=code,
        label=label,
        currency="",
        name="",
        batch_size=0,
        category="",
        pinned=False,
        model_id="",
        duration_minutes=0,
        weight=0.0,
        budget=0.0,
        status=RollingExposurePlanStatus.CREATED,
    )


class RollingExposurePlanRule(Protocol):
    """A rule a rolling exposure plan must pass. Check returns its problems, or none."""

    def check(self, item: RollingExposurePlan) -> list[str]: ...


@dataclass
class RollingExposurePlanRequiredLabelRule:
    message: str

    def check(self, item: RollingExposurePlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposurePlanWeightRangeRule:
    min: float
    max: float

    def check(self, item: RollingExposurePlan) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingExposurePlanRequiredCurrencyRule:
    message: str

    def check(self, item: RollingExposurePlan) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposurePlanValidator:
    """Runs every rule of a rolling exposure plan."""

    rules: list[RollingExposurePlanRule]

    def validate(self, item: RollingExposurePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingExposurePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExposurePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_exposure_plan_validator() -> RollingExposurePlanValidator:
    return RollingExposurePlanValidator(
        rules=[RollingExposurePlanRequiredLabelRule(message="rolling exposure plan needs an entry"), RollingExposurePlanWeightRangeRule(min=3.4, max=785.9), RollingExposurePlanRequiredCurrencyRule(message="rolling exposure plan needs this field")],
    )


class RollingExposurePlanStore(Protocol):
    """Keeps rolling exposure plans by code."""

    def find(self, code: str) -> RollingExposurePlan | None: ...

    def save(self, item: RollingExposurePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExposurePlan]: ...


@dataclass
class MemoryRollingExposurePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExposurePlan]
    order: list[str]

    def find(self, code: str) -> RollingExposurePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExposurePlan) -> None:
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

    def list(self) -> list[RollingExposurePlan]:
        out: list[RollingExposurePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_exposure_plan_store() -> RollingExposurePlanStore:
    return MemoryRollingExposurePlanStore(items={}, order=[])


@dataclass
class CachedRollingExposurePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExposurePlanStore
    entries: dict[str, RollingExposurePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExposurePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExposurePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExposurePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExposurePlan]:
        return self.inner.list()


def new_cached_rolling_exposure_plan_store(
    inner: MemoryRollingExposurePlanStore,
    ttl: int,
    clock: Clock,
) -> RollingExposurePlanStore:
    return CachedRollingExposurePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingExposurePlanQuery:
    """Selects rolling exposure plans. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExposurePlan) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExposurePlan]) -> list[RollingExposurePlan]:
        matched: list[RollingExposurePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_exposure_plans(
    store: RollingExposurePlanStore,
    query: RollingExposurePlanQuery,
) -> list[RollingExposurePlan]:
    return query.apply(store.list())


class RollingExposurePlanStep(Protocol):
    """One step of the rolling exposure plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExposurePlan, value: float) -> float: ...


@dataclass
class TieredRollingExposurePlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExposurePlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingExposurePlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExposurePlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingExposurePlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingExposurePlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingExposurePlanEngine:
    """Runs the rolling exposure plan steps in order and keeps a trace of each."""

    steps: list[RollingExposurePlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingExposurePlan) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingExposurePlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_exposure_plan_engine() -> RollingExposurePlanEngine:
    return RollingExposurePlanEngine(
        steps=[TieredRollingExposurePlanAdjuster(bounds=[727.0, 4366.0, 6991.0, 8789.0], rates=[0.82, 0.87, 1.13, 1.03]), PercentRollingExposurePlanAdjuster(percent=13.1), CapRollingExposurePlanAdjuster(cap=19178.0)],
        trace=[],
        floor=0.5,
        ceiling=10738.3,
    )


def rolling_exposure_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_rolling_exposure_plan(score: float) -> str:
    """Names the band a rolling exposure plan score falls in."""
    if score < 31.4:
        return "minimal"
    if score < 49.1:
        return "elevated"
    if score < 58.6:
        return "medium"
    if score < 82.7:
        return "critical"
    return "watch"


def rolling_exposure_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_exposure_scores_for_plan(items: list[FallbackExposureScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_rolling_exposure_plans_from_score(items: list[FallbackExposureScore]) -> list[RollingExposurePlan]:
    out: list[RollingExposurePlan] = []
    for item in items:
        derived = new_rolling_exposure_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_rolling_exposure_plan(item: RollingExposurePlan) -> str:
    return fallback_exposure_score_bucket(item.effective_exposure())
