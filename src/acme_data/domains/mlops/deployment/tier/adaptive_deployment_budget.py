"""Adaptive deployment budgets: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.agreement.evaluation_slot import EvaluationSlot, evaluation_slot_bucket
from acme_data.domains.mlops.shadow.adjustment.shadow_adjustment import normalize_shadow_adjustment_code
from acme_data.domains.mlops.shadow.adjustment.strict_shadow_window import StrictShadowWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveDeploymentBudgetStatus(StrEnum):
    """Where a adaptive deployment budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveDeploymentBudget:
    """A adaptive deployment budget. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    attempts: int
    revision: int
    source: str
    cost: float
    summary: str
    region: str
    status: AdaptiveDeploymentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeploymentBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeploymentBudgetStatus) -> bool:
        match self.status:
            case AdaptiveDeploymentBudgetStatus.CREATED:
                return next_ == AdaptiveDeploymentBudgetStatus.VALIDATED or next_ == AdaptiveDeploymentBudgetStatus.PUBLISHED
            case AdaptiveDeploymentBudgetStatus.VALIDATED:
                return next_ == AdaptiveDeploymentBudgetStatus.PUBLISHED or next_ == AdaptiveDeploymentBudgetStatus.RETIRED
            case AdaptiveDeploymentBudgetStatus.PUBLISHED:
                match next_:
                    case AdaptiveDeploymentBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDeploymentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive deployment budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'adaptive deployment budget'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.attempts) * float(self.revision), 2)

    def copy(self) -> AdaptiveDeploymentBudget:
        return AdaptiveDeploymentBudget(
            code=self.code,
            title=self.title,
            column=self.column,
            attempts=self.attempts,
            revision=self.revision,
            source=self.source,
            cost=self.cost,
            summary=self.summary,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_deployment_budget(code: str, title: str) -> AdaptiveDeploymentBudget:
    """Starts a adaptive deployment budget in status created."""
    return AdaptiveDeploymentBudget(
        code=code,
        title=title,
        column="",
        attempts=0,
        revision=0,
        source="",
        cost=0.0,
        summary="",
        region="",
        status=AdaptiveDeploymentBudgetStatus.CREATED,
    )


class AdaptiveDeploymentBudgetRule(Protocol):
    """A rule a adaptive deployment budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeploymentBudget) -> list[str]: ...


@dataclass
class AdaptiveDeploymentBudgetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDeploymentBudget) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDeploymentBudgetCostRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDeploymentBudget) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDeploymentBudgetAllowedRegionRule:
    allowed: list[str]

    def check(self, item: AdaptiveDeploymentBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is stale"]
        return []


@dataclass
class AdaptiveDeploymentBudgetRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveDeploymentBudget) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentBudgetRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveDeploymentBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentBudgetValidator:
    """Runs every rule of a adaptive deployment budget."""

    rules: list[AdaptiveDeploymentBudgetRule]

    def validate(self, item: AdaptiveDeploymentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDeploymentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeploymentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_deployment_budget_validator() -> AdaptiveDeploymentBudgetValidator:
    return AdaptiveDeploymentBudgetValidator(
        rules=[AdaptiveDeploymentBudgetRevisionRangeRule(min=32, max=3600), AdaptiveDeploymentBudgetCostRangeRule(min=2.8, max=2377.3), AdaptiveDeploymentBudgetAllowedRegionRule(allowed=["tiered", "regional", "regional"]), AdaptiveDeploymentBudgetRequiredColumnRule(message="adaptive deployment budget needs this field"), AdaptiveDeploymentBudgetRequiredTitleRule(message="adaptive deployment budget needs a value")],
    )


class AdaptiveDeploymentBudgetStore(Protocol):
    """Keeps adaptive deployment budgets by code."""

    def find(self, code: str) -> AdaptiveDeploymentBudget | None: ...

    def save(self, item: AdaptiveDeploymentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDeploymentBudget]: ...


@dataclass
class MemoryAdaptiveDeploymentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDeploymentBudget]
    order: list[str]

    def find(self, code: str) -> AdaptiveDeploymentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDeploymentBudget) -> None:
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

    def list(self) -> list[AdaptiveDeploymentBudget]:
        out: list[AdaptiveDeploymentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_deployment_budget_store() -> AdaptiveDeploymentBudgetStore:
    return MemoryAdaptiveDeploymentBudgetStore(items={}, order=[])


@dataclass
class CachedAdaptiveDeploymentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDeploymentBudgetStore
    entries: dict[str, AdaptiveDeploymentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDeploymentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDeploymentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDeploymentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDeploymentBudget]:
        return self.inner.list()


def new_cached_adaptive_deployment_budget_store(
    inner: MemoryAdaptiveDeploymentBudgetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDeploymentBudgetStore:
    return CachedAdaptiveDeploymentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDeploymentBudgetQuery:
    """Selects adaptive deployment budgets. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDeploymentBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDeploymentBudget]) -> list[AdaptiveDeploymentBudget]:
        matched: list[AdaptiveDeploymentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_deployment_budgets(
    store: AdaptiveDeploymentBudgetStore,
    query: AdaptiveDeploymentBudgetQuery,
) -> list[AdaptiveDeploymentBudget]:
    return query.apply(store.list())


class AdaptiveDeploymentBudgetStep(Protocol):
    """One step of the adaptive deployment budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDeploymentBudget, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveDeploymentBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDeploymentBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveDeploymentBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDeploymentBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveDeploymentBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDeploymentBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceAdaptiveDeploymentBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AdaptiveDeploymentBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveDeploymentBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDeploymentBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveDeploymentBudgetEngine:
    """Runs the adaptive deployment budget steps in order and keeps a trace of each."""

    steps: list[AdaptiveDeploymentBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveDeploymentBudget) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDeploymentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_deployment_budget_engine(flags: Registry) -> AdaptiveDeploymentBudgetEngine:
    return AdaptiveDeploymentBudgetEngine(
        steps=[FlaggedAdaptiveDeploymentBudgetAdjuster(flags=flags, flag="adaptive-deployment-budget-lenient", percent=-9.2), MinimumAdaptiveDeploymentBudgetAdjuster(minimum=17.0), TieredAdaptiveDeploymentBudgetAdjuster(bounds=[1520.0, 4467.0, 7815.0, 9531.0], rates=[0.85, 0.96, 0.92, 0.98]), SourceAdaptiveDeploymentBudgetAdjuster(factors={"retail": 0.79}), RoundingAdaptiveDeploymentBudgetAdjuster(step=0.1)],
        trace=[],
        floor=0.1,
        ceiling=4116.2,
    )


@dataclass
class AdaptiveDeploymentBudgetView:
    """How screens and exports show a adaptive deployment budget."""

    code_text: str
    title_text: str
    column_text: str
    attempts_text: str
    revision: str
    source: str
    cost: str
    summary_text: str
    region: str
    status_label: str


def to_adaptive_deployment_budget_view(item: AdaptiveDeploymentBudget) -> AdaptiveDeploymentBudgetView:
    return AdaptiveDeploymentBudgetView(
        code_text=item.code,
        title_text=item.title,
        column_text=item.column,
        attempts_text=str(item.attempts),
        revision=str(item.revision),
        source=item.source,
        cost=format(item.cost, ".2f"),
        summary_text=item.summary,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_deployment_budget_views(
    items: list[AdaptiveDeploymentBudget],
) -> list[AdaptiveDeploymentBudgetView]:
    views: list[AdaptiveDeploymentBudgetView] = []
    for item in items:
        views.append(to_adaptive_deployment_budget_view(item))
    return views


def sum_adaptive_deployment_budget_view(view: AdaptiveDeploymentBudgetView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_revision = int(view.revision)
    parsed_cost = float(view.cost)
    return float(parsed_attempts) + float(parsed_revision) + parsed_cost


@dataclass
class AdaptiveDeploymentBudgetDesk:
    """Moves adaptive deployment budgets through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDeploymentBudgetStore
    validator: AdaptiveDeploymentBudgetValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDeploymentBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive deployment budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDeploymentBudgetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive deployment budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDeploymentBudgetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive deployment budget {code} not found")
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


def new_adaptive_deployment_budget_desk(
    store: AdaptiveDeploymentBudgetStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveDeploymentBudgetDesk:
    return AdaptiveDeploymentBudgetDesk(
        store=store,
        validator=default_adaptive_deployment_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_deployment_budget_engine(flags),
    )


def merge_adaptive_deployment_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_deployment_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77434.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77434.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_evaluation_slots_for_budget(items: list[EvaluationSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_adaptive_deployment_budgets_from_slot(items: list[EvaluationSlot]) -> list[AdaptiveDeploymentBudget]:
    out: list[AdaptiveDeploymentBudget] = []
    for item in items:
        derived = new_adaptive_deployment_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_adaptive_deployment_budget(item: AdaptiveDeploymentBudget) -> str:
    return evaluation_slot_bucket(item.effective_load())


def summarize_strict_shadow_windows_for_budget(items: list[StrictShadowWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_adaptive_deployment_budgets_from_window(
    items: list[StrictShadowWindow],
) -> list[AdaptiveDeploymentBudget]:
    out: list[AdaptiveDeploymentBudget] = []
    for item in items:
        derived = new_adaptive_deployment_budget(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_adaptive_deployment_budget(item: AdaptiveDeploymentBudget) -> str:
    return normalize_shadow_adjustment_code(item.code)
