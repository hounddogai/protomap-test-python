"""Primary training run budgets: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.preference.regional_feature_view_assignment import (
    regional_feature_view_assignment_weight,
)
from acme_data.domains.mlops.feature_view.preference.tiered_feature_view_preference import (
    TieredFeatureViewPreference,
)
from acme_data.domains.mlops.rollback.allocation.primary_rollback_mapping import (
    PrimaryRollbackMapping,
    normalize_primary_rollback_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryTrainingRunBudgetStatus(StrEnum):
    """Where a primary training run budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryTrainingRunBudget:
    """A primary training run budget as the training run team keeps it."""

    code: str
    title: str
    source: str
    quantity: int
    freshness_hours: int
    retries: int
    ceiling: float
    status: PrimaryTrainingRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTrainingRunBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryTrainingRunBudgetStatus) -> bool:
        match self.status:
            case PrimaryTrainingRunBudgetStatus.OPEN:
                return next_ == PrimaryTrainingRunBudgetStatus.REOPENED
            case PrimaryTrainingRunBudgetStatus.IN_REVIEW:
                return next_ == PrimaryTrainingRunBudgetStatus.RESOLVED
            case PrimaryTrainingRunBudgetStatus.RESOLVED:
                match next_:
                    case PrimaryTrainingRunBudgetStatus.REOPENED | PrimaryTrainingRunBudgetStatus.ARCHIVED:
                        return True
                return False
            case PrimaryTrainingRunBudgetStatus.REOPENED:
                match next_:
                    case PrimaryTrainingRunBudgetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryTrainingRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary training run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary training run budget'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.retries) - float(self.quantity), 2)

    def copy(self) -> PrimaryTrainingRunBudget:
        return PrimaryTrainingRunBudget(
            code=self.code,
            title=self.title,
            source=self.source,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_training_run_budget(code: str, title: str) -> PrimaryTrainingRunBudget:
    """Starts a primary training run budget in status open."""
    return PrimaryTrainingRunBudget(
        code=code,
        title=title,
        source="",
        quantity=0,
        freshness_hours=0,
        retries=0,
        ceiling=0.0,
        status=PrimaryTrainingRunBudgetStatus.OPEN,
    )


class PrimaryTrainingRunBudgetRule(Protocol):
    """A rule a primary training run budget must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTrainingRunBudget) -> list[str]: ...


@dataclass
class PrimaryTrainingRunBudgetCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryTrainingRunBudget) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PrimaryTrainingRunBudgetSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunBudget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunBudgetRequiredTitleRule:
    message: str

    def check(self, item: PrimaryTrainingRunBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunBudgetTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunBudgetRequiredSourceRule:
    message: str

    def check(self, item: PrimaryTrainingRunBudget) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunBudgetValidator:
    """Runs every rule of a primary training run budget."""

    rules: list[PrimaryTrainingRunBudgetRule]

    def validate(self, item: PrimaryTrainingRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryTrainingRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTrainingRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_training_run_budget_validator() -> PrimaryTrainingRunBudgetValidator:
    return PrimaryTrainingRunBudgetValidator(
        rules=[PrimaryTrainingRunBudgetCeilingRangeRule(min=7.0, max=2557.9), PrimaryTrainingRunBudgetSourceLengthRule(max_length=16), PrimaryTrainingRunBudgetRequiredTitleRule(message="primary training run budget needs a value"), PrimaryTrainingRunBudgetTitleLengthRule(max_length=64), PrimaryTrainingRunBudgetRequiredSourceRule(message="primary training run budget needs this field")],
    )


class PrimaryTrainingRunBudgetStore(Protocol):
    """Keeps primary training run budgets by code."""

    def find(self, code: str) -> PrimaryTrainingRunBudget | None: ...

    def save(self, item: PrimaryTrainingRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTrainingRunBudget]: ...


@dataclass
class MemoryPrimaryTrainingRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTrainingRunBudget]
    order: list[str]

    def find(self, code: str) -> PrimaryTrainingRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTrainingRunBudget) -> None:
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

    def list(self) -> list[PrimaryTrainingRunBudget]:
        out: list[PrimaryTrainingRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_training_run_budget_store() -> PrimaryTrainingRunBudgetStore:
    return MemoryPrimaryTrainingRunBudgetStore(items={}, order=[])


@dataclass
class CachedPrimaryTrainingRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTrainingRunBudgetStore
    entries: dict[str, PrimaryTrainingRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTrainingRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTrainingRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTrainingRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTrainingRunBudget]:
        return self.inner.list()


def new_cached_primary_training_run_budget_store(
    inner: MemoryPrimaryTrainingRunBudgetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTrainingRunBudgetStore:
    return CachedPrimaryTrainingRunBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTrainingRunBudgetQuery:
    """Selects primary training run budgets. Empty fields match all."""

    source: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTrainingRunBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTrainingRunBudget]) -> list[PrimaryTrainingRunBudget]:
        matched: list[PrimaryTrainingRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_training_run_budgets(
    store: PrimaryTrainingRunBudgetStore,
    query: PrimaryTrainingRunBudgetQuery,
) -> list[PrimaryTrainingRunBudget]:
    return query.apply(store.list())


class PrimaryTrainingRunBudgetFactor(Protocol):
    """One step of the primary training run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTrainingRunBudget, value: float) -> float: ...


@dataclass
class PrimaryTrainingRunBudgetRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: PrimaryTrainingRunBudget, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumPrimaryTrainingRunBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryTrainingRunBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryTrainingRunBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryTrainingRunBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryTrainingRunBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryTrainingRunBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryTrainingRunBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryTrainingRunBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourcePrimaryTrainingRunBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryTrainingRunBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryTrainingRunBudgetEngine:
    """Runs the primary training run budget steps in order and keeps a trace of each."""

    steps: list[PrimaryTrainingRunBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryTrainingRunBudget) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryTrainingRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_training_run_budget_engine() -> PrimaryTrainingRunBudgetEngine:
    return PrimaryTrainingRunBudgetEngine(
        steps=[PrimaryTrainingRunBudgetRetriesOffsetAdjuster(weight=1.69), MinimumPrimaryTrainingRunBudgetAdjuster(minimum=32.8), PercentPrimaryTrainingRunBudgetAdjuster(percent=-18.9), RoundingPrimaryTrainingRunBudgetAdjuster(step=1.0), TieredPrimaryTrainingRunBudgetAdjuster(bounds=[524.0, 7964.0, 8055.0], rates=[1.06, 1.1, 1.0]), SourcePrimaryTrainingRunBudgetAdjuster(factors={"central": 0.98, "retail": 1.15})],
        trace=[],
        floor=3.1,
        ceiling=48472.6,
    )


@dataclass
class PrimaryTrainingRunBudgetView:
    """How screens and exports show a primary training run budget."""

    code_text: str
    title: str
    source_text: str
    quantity_text: str
    freshness_hours: str
    retries: str
    ceiling: str
    status_label: str


def to_primary_training_run_budget_view(item: PrimaryTrainingRunBudget) -> PrimaryTrainingRunBudgetView:
    return PrimaryTrainingRunBudgetView(
        code_text=item.code,
        title=item.title,
        source_text=item.source,
        quantity_text=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        retries=str(item.retries),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_training_run_budget_views(
    items: list[PrimaryTrainingRunBudget],
) -> list[PrimaryTrainingRunBudgetView]:
    views: list[PrimaryTrainingRunBudgetView] = []
    for item in items:
        views.append(to_primary_training_run_budget_view(item))
    return views


def sum_primary_training_run_budget_view(view: PrimaryTrainingRunBudgetView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_retries = int(view.retries)
    return float(parsed_quantity) + float(parsed_freshness_hours) + float(parsed_retries)


def merge_primary_training_run_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_training_run_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_feature_view_preferences_for_budget(
    items: list[TieredFeatureViewPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_primary_training_run_budgets_from_preference(
    items: list[TieredFeatureViewPreference],
) -> list[PrimaryTrainingRunBudget]:
    out: list[PrimaryTrainingRunBudget] = []
    for item in items:
        derived = new_primary_training_run_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_primary_training_run_budget(item: PrimaryTrainingRunBudget) -> float:
    return regional_feature_view_assignment_weight(3, True)


def summarize_primary_rollback_mappings_for_budget(items: list[PrimaryRollbackMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_training_run_budgets_from_mapping(
    items: list[PrimaryRollbackMapping],
) -> list[PrimaryTrainingRunBudget]:
    out: list[PrimaryTrainingRunBudget] = []
    for item in items:
        derived = new_primary_training_run_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_primary_training_run_budget_extra(item: PrimaryTrainingRunBudget) -> str:
    return normalize_primary_rollback_mapping_code(item.code)
