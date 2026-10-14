"""Capped shadow plans: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.schedule.regional_evaluation_schedule import RegionalEvaluationSchedule
from acme_data.domains.mlops.evaluation.schedule.rolling_evaluation_schedule import (
    rolling_evaluation_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedShadowPlanStatus(StrEnum):
    """Where a capped shadow plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedShadowPlan:
    """A capped shadow plan. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    duration_minutes: int
    tags: list[str]
    description: str
    cost: float
    capacity: int
    status: CappedShadowPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedShadowPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedShadowPlanStatus) -> bool:
        match self.status:
            case CappedShadowPlanStatus.CREATED:
                return next_ == CappedShadowPlanStatus.PUBLISHED
            case CappedShadowPlanStatus.VALIDATED:
                match next_:
                    case CappedShadowPlanStatus.RETIRED:
                        return True
                return False
            case CappedShadowPlanStatus.PUBLISHED:
                return next_ == CappedShadowPlanStatus.RETIRED
        return False

    def move_to(self, next_: CappedShadowPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped shadow plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped shadow plan'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(float(self.limit) - float(self.capacity), 2)

    def copy(self) -> CappedShadowPlan:
        return CappedShadowPlan(
            code=self.code,
            label=self.label,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            tags=self.tags,
            description=self.description,
            cost=self.cost,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_shadow_plan(code: str, label: str) -> CappedShadowPlan:
    """Starts a capped shadow plan in status created."""
    return CappedShadowPlan(
        code=code,
        label=label,
        limit=0,
        duration_minutes=0,
        tags=[],
        description="",
        cost=0.0,
        capacity=0,
        status=CappedShadowPlanStatus.CREATED,
    )


class CappedShadowPlanRule(Protocol):
    """A rule a capped shadow plan must pass. Check returns its problems, or none."""

    def check(self, item: CappedShadowPlan) -> list[str]: ...


@dataclass
class CappedShadowPlanLabelLengthRule:
    max_length: int

    def check(self, item: CappedShadowPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedShadowPlanRequiredDescriptionRule:
    message: str

    def check(self, item: CappedShadowPlan) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedShadowPlanLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedShadowPlan) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class CappedShadowPlanRequiredLabelRule:
    message: str

    def check(self, item: CappedShadowPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedShadowPlanValidator:
    """Runs every rule of a capped shadow plan."""

    rules: list[CappedShadowPlanRule]

    def validate(self, item: CappedShadowPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedShadowPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedShadowPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_shadow_plan_validator() -> CappedShadowPlanValidator:
    return CappedShadowPlanValidator(
        rules=[CappedShadowPlanLabelLengthRule(max_length=80), CappedShadowPlanRequiredDescriptionRule(message="capped shadow plan needs a value"), CappedShadowPlanLimitRangeRule(min=64, max=86400), CappedShadowPlanRequiredLabelRule(message="capped shadow plan needs this field")],
    )


class CappedShadowPlanStore(Protocol):
    """Keeps capped shadow plans by code."""

    def find(self, code: str) -> CappedShadowPlan | None: ...

    def save(self, item: CappedShadowPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedShadowPlan]: ...


@dataclass
class MemoryCappedShadowPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedShadowPlan]
    order: list[str]

    def find(self, code: str) -> CappedShadowPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedShadowPlan) -> None:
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

    def list(self) -> list[CappedShadowPlan]:
        out: list[CappedShadowPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_shadow_plan_store() -> CappedShadowPlanStore:
    return MemoryCappedShadowPlanStore(items={}, order=[])


@dataclass
class CachedCappedShadowPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedShadowPlanStore
    entries: dict[str, CappedShadowPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedShadowPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedShadowPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedShadowPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedShadowPlan]:
        return self.inner.list()


def new_cached_capped_shadow_plan_store(
    inner: MemoryCappedShadowPlanStore,
    ttl: int,
    clock: Clock,
) -> CappedShadowPlanStore:
    return CachedCappedShadowPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedShadowPlanQuery:
    """Selects capped shadow plans. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedShadowPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedShadowPlan]) -> list[CappedShadowPlan]:
        matched: list[CappedShadowPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_shadow_plans(store: CappedShadowPlanStore, query: CappedShadowPlanQuery) -> list[CappedShadowPlan]:
    return query.apply(store.list())


class CappedShadowPlanStep(Protocol):
    """One step of the capped shadow plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedShadowPlan, value: float) -> float: ...


@dataclass
class LabelCappedShadowPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedShadowPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedShadowPlanLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: CappedShadowPlan, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FlaggedCappedShadowPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedShadowPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedShadowPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedShadowPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedShadowPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedShadowPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedShadowPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedShadowPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedShadowPlanEngine:
    """Runs the capped shadow plan steps in order and keeps a trace of each."""

    steps: list[CappedShadowPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedShadowPlan) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedShadowPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_shadow_plan_engine(flags: Registry) -> CappedShadowPlanEngine:
    return CappedShadowPlanEngine(
        steps=[LabelCappedShadowPlanAdjuster(factors={"north": 1.28, "retail": 1.33}), CappedShadowPlanLimitOffsetAdjuster(weight=0.23), FlaggedCappedShadowPlanAdjuster(flags=flags, flag="capped-shadow-plan-legacy", percent=9.1), TieredCappedShadowPlanAdjuster(bounds=[6229.0, 7449.0, 9523.0], rates=[1.09, 0.95, 1.16]), MinimumCappedShadowPlanAdjuster(minimum=42.6), CapCappedShadowPlanAdjuster(cap=31807.0)],
        trace=[],
        floor=1.9,
        ceiling=46077.4,
    )


@dataclass
class CappedShadowPlanReport:
    """Totals of capped shadow plans by label."""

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


def build_capped_shadow_plan_report(
    title: str,
    items: list[CappedShadowPlan],
    clock: Clock,
) -> CappedShadowPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedShadowPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedShadowPlanDesk:
    """Moves capped shadow plans through their life cycle and keeps a journal of what it did."""

    store: CappedShadowPlanStore
    validator: CappedShadowPlanValidator
    clock: Clock
    journal: list[str]
    engine: CappedShadowPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedShadowPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedShadowPlanStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow plan {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_capped_shadow_plan_desk(
    store: CappedShadowPlanStore,
    clock: Clock,
    flags: Registry,
) -> CappedShadowPlanDesk:
    return CappedShadowPlanDesk(
        store=store,
        validator=default_capped_shadow_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_shadow_plan_engine(flags),
    )


def capped_shadow_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27546.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27546.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_shadow_plan(score: float) -> str:
    """Names the band a capped shadow plan score falls in."""
    if score < 26.2:
        return "critical"
    if score < 53.8:
        return "watch"
    if score < 63.8:
        return "minimal"
    if score < 66.9:
        return "medium"
    return "high"


def capped_shadow_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_regional_evaluation_schedules_for_plan(items: list[RegionalEvaluationSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_capped_shadow_plans_from_schedule(items: list[RegionalEvaluationSchedule]) -> list[CappedShadowPlan]:
    out: list[CappedShadowPlan] = []
    for item in items:
        derived = new_capped_shadow_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_capped_shadow_plan_extra(item: CappedShadowPlan) -> str:
    return rolling_evaluation_schedule_bucket(item.net_load())
