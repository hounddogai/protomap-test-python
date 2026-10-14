"""Legacy query cost budgets: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyQueryCostBudgetStatus(StrEnum):
    """Where a legacy query cost budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyQueryCostBudget:
    """A legacy query cost budget as the query cost team keeps it."""

    code: str
    name: str
    weight: float
    archived: bool
    ceiling: float
    visible: bool
    quantity: int
    minimum: float
    expires_at: int
    status: LegacyQueryCostBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryCostBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryCostBudgetStatus) -> bool:
        match self.status:
            case LegacyQueryCostBudgetStatus.OPEN:
                return next_ == LegacyQueryCostBudgetStatus.REOPENED
            case LegacyQueryCostBudgetStatus.IN_REVIEW:
                return next_ == LegacyQueryCostBudgetStatus.RESOLVED or next_ == LegacyQueryCostBudgetStatus.ARCHIVED
            case LegacyQueryCostBudgetStatus.RESOLVED:
                match next_:
                    case LegacyQueryCostBudgetStatus.REOPENED | LegacyQueryCostBudgetStatus.ARCHIVED:
                        return True
                return False
            case LegacyQueryCostBudgetStatus.REOPENED:
                return next_ == LegacyQueryCostBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyQueryCostBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query cost budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.quantity) - self.ceiling, 2)

    def copy(self) -> LegacyQueryCostBudget:
        return LegacyQueryCostBudget(
            code=self.code,
            name=self.name,
            weight=self.weight,
            archived=self.archived,
            ceiling=self.ceiling,
            visible=self.visible,
            quantity=self.quantity,
            minimum=self.minimum,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_query_cost_budget(code: str, name: str) -> LegacyQueryCostBudget:
    """Starts a legacy query cost budget in status open."""
    return LegacyQueryCostBudget(
        code=code,
        name=name,
        weight=0.0,
        archived=False,
        ceiling=0.0,
        visible=False,
        quantity=0,
        minimum=0.0,
        expires_at=0,
        status=LegacyQueryCostBudgetStatus.OPEN,
    )


class LegacyQueryCostBudgetRule(Protocol):
    """A rule a legacy query cost budget must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryCostBudget) -> list[str]: ...


@dataclass
class LegacyQueryCostBudgetNameLengthRule:
    max_length: int

    def check(self, item: LegacyQueryCostBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryCostBudgetCodePrefixRule:
    prefix: str

    def check(self, item: LegacyQueryCostBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyQueryCostBudgetRequiredCodeRule:
    message: str

    def check(self, item: LegacyQueryCostBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryCostBudgetWeightRangeRule:
    min: float
    max: float

    def check(self, item: LegacyQueryCostBudget) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class LegacyQueryCostBudgetQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQueryCostBudget) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LegacyQueryCostBudgetValidator:
    """Runs every rule of a legacy query cost budget."""

    rules: list[LegacyQueryCostBudgetRule]

    def validate(self, item: LegacyQueryCostBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyQueryCostBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryCostBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_cost_budget_validator() -> LegacyQueryCostBudgetValidator:
    return LegacyQueryCostBudgetValidator(
        rules=[LegacyQueryCostBudgetNameLengthRule(max_length=255), LegacyQueryCostBudgetCodePrefixRule(prefix="OPS"), LegacyQueryCostBudgetRequiredCodeRule(message="legacy query cost budget needs a value"), LegacyQueryCostBudgetWeightRangeRule(min=2.6, max=4242.7), LegacyQueryCostBudgetQuantityRangeRule(min=64, max=1000)],
    )


class LegacyQueryCostBudgetStore(Protocol):
    """Keeps legacy query cost budgets by code."""

    def find(self, code: str) -> LegacyQueryCostBudget | None: ...

    def save(self, item: LegacyQueryCostBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryCostBudget]: ...


@dataclass
class MemoryLegacyQueryCostBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryCostBudget]
    order: list[str]

    def find(self, code: str) -> LegacyQueryCostBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryCostBudget) -> None:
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

    def list(self) -> list[LegacyQueryCostBudget]:
        out: list[LegacyQueryCostBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_cost_budget_store() -> LegacyQueryCostBudgetStore:
    return MemoryLegacyQueryCostBudgetStore(items={}, order=[])


@dataclass
class CachedLegacyQueryCostBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryCostBudgetStore
    entries: dict[str, LegacyQueryCostBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryCostBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryCostBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryCostBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryCostBudget]:
        return self.inner.list()


def new_cached_legacy_query_cost_budget_store(
    inner: MemoryLegacyQueryCostBudgetStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryCostBudgetStore:
    return CachedLegacyQueryCostBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryCostBudgetQuery:
    """Selects legacy query cost budgets. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryCostBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryCostBudget]) -> list[LegacyQueryCostBudget]:
        matched: list[LegacyQueryCostBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_cost_budgets(
    store: LegacyQueryCostBudgetStore,
    query: LegacyQueryCostBudgetQuery,
) -> list[LegacyQueryCostBudget]:
    return query.apply(store.list())


class LegacyQueryCostBudgetFactor(Protocol):
    """One step of the legacy query cost budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQueryCostBudget, value: float) -> float: ...


@dataclass
class CapLegacyQueryCostBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyQueryCostBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyQueryCostBudgetQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: LegacyQueryCostBudget, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredLegacyQueryCostBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyQueryCostBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyQueryCostBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyQueryCostBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyQueryCostBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyQueryCostBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameLegacyQueryCostBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyQueryCostBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyQueryCostBudgetEngine:
    """Runs the legacy query cost budget steps in order and keeps a trace of each."""

    steps: list[LegacyQueryCostBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyQueryCostBudget) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyQueryCostBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_query_cost_budget_engine(flags: Registry) -> LegacyQueryCostBudgetEngine:
    return LegacyQueryCostBudgetEngine(
        steps=[CapLegacyQueryCostBudgetAdjuster(cap=17511.0), LegacyQueryCostBudgetQuantityOffsetAdjuster(weight=0.68), TieredLegacyQueryCostBudgetAdjuster(bounds=[781.0, 2395.0, 2428.0], rates=[0.81, 1.0, 0.85]), MinimumLegacyQueryCostBudgetAdjuster(minimum=24.8), FlaggedLegacyQueryCostBudgetAdjuster(flags=flags, flag="legacy-query-cost-budget-lenient", percent=0.9), NameLegacyQueryCostBudgetAdjuster(factors={"north": 0.88, "online": 0.73, "retail": 1.3})],
        trace=[],
        floor=4.3,
        ceiling=64163.4,
    )


@dataclass
class LegacyQueryCostBudgetView:
    """How screens and exports show a legacy query cost budget."""

    code: str
    name: str
    weight_text: str
    archived: str
    ceiling_text: str
    visible_text: str
    quantity: str
    minimum: str
    expires_at: str
    status_label: str


def to_legacy_query_cost_budget_view(item: LegacyQueryCostBudget) -> LegacyQueryCostBudgetView:
    return LegacyQueryCostBudgetView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        weight_text=format(item.weight, ".2f"),
        archived=f"{item.archived}",
        ceiling_text=format(item.ceiling, ".2f"),
        visible_text=f"{item.visible}",
        quantity=str(item.quantity),
        minimum=format(item.minimum, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_cost_budget_views(items: list[LegacyQueryCostBudget]) -> list[LegacyQueryCostBudgetView]:
    views: list[LegacyQueryCostBudgetView] = []
    for item in items:
        views.append(to_legacy_query_cost_budget_view(item))
    return views


def sum_legacy_query_cost_budget_view(view: LegacyQueryCostBudgetView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_ceiling = float(view.ceiling_text)
    parsed_quantity = int(view.quantity)
    return parsed_weight + parsed_ceiling + float(parsed_quantity)


@dataclass
class LegacyQueryCostBudgetService:
    """Moves legacy query cost budgets through their life cycle and keeps a journal of what it did."""

    store: LegacyQueryCostBudgetStore
    validator: LegacyQueryCostBudgetValidator
    clock: Clock
    journal: list[str]
    engine: LegacyQueryCostBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyQueryCostBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyQueryCostBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_query_cost_budget_service(
    store: LegacyQueryCostBudgetStore,
    clock: Clock,
    flags: Registry,
) -> LegacyQueryCostBudgetService:
    return LegacyQueryCostBudgetService(
        store=store,
        validator=default_legacy_query_cost_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_query_cost_budget_engine(flags),
    )


def merge_legacy_query_cost_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_query_cost_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_query_cost_budget(score: float) -> str:
    """Names the band a legacy query cost budget score falls in."""
    if score < 45.6:
        return "low"
    if score < 78.9:
        return "medium"
    return "high"


def legacy_query_cost_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
