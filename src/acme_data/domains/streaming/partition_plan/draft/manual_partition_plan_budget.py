"""Manual partition plan budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualPartitionPlanBudgetStatus(StrEnum):
    """Where a manual partition plan budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualPartitionPlanBudget:
    """The record of a manual partition plan budget and its current status."""

    code: str
    name: str
    ceiling: float
    feature_name: str
    timezone: str
    description: str
    category: str
    source: str
    owner_id: str
    column: str
    status: ManualPartitionPlanBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPartitionPlanBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualPartitionPlanBudgetStatus) -> bool:
        match self.status:
            case ManualPartitionPlanBudgetStatus.OPEN:
                return next_ == ManualPartitionPlanBudgetStatus.RESOLVED or next_ == ManualPartitionPlanBudgetStatus.ARCHIVED
            case ManualPartitionPlanBudgetStatus.IN_REVIEW:
                match next_:
                    case ManualPartitionPlanBudgetStatus.REOPENED:
                        return True
                return False
            case ManualPartitionPlanBudgetStatus.RESOLVED:
                match next_:
                    case ManualPartitionPlanBudgetStatus.REOPENED | ManualPartitionPlanBudgetStatus.ARCHIVED:
                        return True
                return False
            case ManualPartitionPlanBudgetStatus.REOPENED:
                return next_ == ManualPartitionPlanBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualPartitionPlanBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual partition plan budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> ManualPartitionPlanBudget:
        return ManualPartitionPlanBudget(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            timezone=self.timezone,
            description=self.description,
            category=self.category,
            source=self.source,
            owner_id=self.owner_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_partition_plan_budget(code: str, name: str) -> ManualPartitionPlanBudget:
    """Starts a manual partition plan budget in status open."""
    return ManualPartitionPlanBudget(
        code=code,
        name=name,
        ceiling=0.0,
        feature_name="",
        timezone="",
        description="",
        category="",
        source="",
        owner_id="",
        column="",
        status=ManualPartitionPlanBudgetStatus.OPEN,
    )


class ManualPartitionPlanBudgetRule(Protocol):
    """A rule a manual partition plan budget must pass. Check returns its problems, or none."""

    def check(self, item: ManualPartitionPlanBudget) -> list[str]: ...


@dataclass
class ManualPartitionPlanBudgetAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ManualPartitionPlanBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is below minimum"]
        return []


@dataclass
class ManualPartitionPlanBudgetNameLengthRule:
    max_length: int

    def check(self, item: ManualPartitionPlanBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPartitionPlanBudgetFeatureNameLengthRule:
    max_length: int

    def check(self, item: ManualPartitionPlanBudget) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPartitionPlanBudgetRequiredTimezoneRule:
    message: str

    def check(self, item: ManualPartitionPlanBudget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPartitionPlanBudgetValidator:
    """Runs every rule of a manual partition plan budget."""

    rules: list[ManualPartitionPlanBudgetRule]

    def validate(self, item: ManualPartitionPlanBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPartitionPlanBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPartitionPlanBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_partition_plan_budget_validator() -> ManualPartitionPlanBudgetValidator:
    return ManualPartitionPlanBudgetValidator(
        rules=[ManualPartitionPlanBudgetAllowedColumnRule(allowed=["capped", "global", "legacy"]), ManualPartitionPlanBudgetNameLengthRule(max_length=3600), ManualPartitionPlanBudgetFeatureNameLengthRule(max_length=32), ManualPartitionPlanBudgetRequiredTimezoneRule(message="manual partition plan budget needs an entry")],
    )


class ManualPartitionPlanBudgetStore(Protocol):
    """Keeps manual partition plan budgets by code."""

    def find(self, code: str) -> ManualPartitionPlanBudget | None: ...

    def save(self, item: ManualPartitionPlanBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPartitionPlanBudget]: ...


@dataclass
class MemoryManualPartitionPlanBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPartitionPlanBudget]
    order: list[str]

    def find(self, code: str) -> ManualPartitionPlanBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPartitionPlanBudget) -> None:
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

    def list(self) -> list[ManualPartitionPlanBudget]:
        out: list[ManualPartitionPlanBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_partition_plan_budget_store() -> ManualPartitionPlanBudgetStore:
    return MemoryManualPartitionPlanBudgetStore(items={}, order=[])


@dataclass
class CachedManualPartitionPlanBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPartitionPlanBudgetStore
    entries: dict[str, ManualPartitionPlanBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPartitionPlanBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPartitionPlanBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPartitionPlanBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPartitionPlanBudget]:
        return self.inner.list()


def new_cached_manual_partition_plan_budget_store(
    inner: MemoryManualPartitionPlanBudgetStore,
    ttl: int,
    clock: Clock,
) -> ManualPartitionPlanBudgetStore:
    return CachedManualPartitionPlanBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualPartitionPlanBudgetQuery:
    """Selects manual partition plan budgets. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPartitionPlanBudget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPartitionPlanBudget]) -> list[ManualPartitionPlanBudget]:
        matched: list[ManualPartitionPlanBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_partition_plan_budgets(
    store: ManualPartitionPlanBudgetStore,
    query: ManualPartitionPlanBudgetQuery,
) -> list[ManualPartitionPlanBudget]:
    return query.apply(store.list())


class ManualPartitionPlanBudgetFactor(Protocol):
    """One step of the manual partition plan budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualPartitionPlanBudget, value: float) -> float: ...


@dataclass
class RoundingManualPartitionPlanBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualPartitionPlanBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualPartitionPlanBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualPartitionPlanBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualPartitionPlanBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualPartitionPlanBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualPartitionPlanBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualPartitionPlanBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualPartitionPlanBudgetCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ManualPartitionPlanBudget, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class CategoryManualPartitionPlanBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ManualPartitionPlanBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualPartitionPlanBudgetEngine:
    """Runs the manual partition plan budget steps in order and keeps a trace of each."""

    steps: list[ManualPartitionPlanBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualPartitionPlanBudget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualPartitionPlanBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_partition_plan_budget_engine() -> ManualPartitionPlanBudgetEngine:
    return ManualPartitionPlanBudgetEngine(
        steps=[RoundingManualPartitionPlanBudgetAdjuster(step=0.1), TieredManualPartitionPlanBudgetAdjuster(bounds=[3039.0, 8610.0], rates=[0.84, 0.84]), CapManualPartitionPlanBudgetAdjuster(cap=14231.0), PercentManualPartitionPlanBudgetAdjuster(percent=2.2), ManualPartitionPlanBudgetCeilingOffsetAdjuster(weight=0.06), CategoryManualPartitionPlanBudgetAdjuster(factors={"north": 0.97, "east": 0.94})],
        trace=[],
        floor=0.5,
        ceiling=26362.2,
    )


@dataclass
class ManualPartitionPlanBudgetView:
    """How screens and exports show a manual partition plan budget."""

    code: str
    name_text: str
    ceiling: str
    feature_name_text: str
    timezone_text: str
    description_text: str
    category: str
    source: str
    owner_id_text: str
    column: str
    status_label: str


def to_manual_partition_plan_budget_view(item: ManualPartitionPlanBudget) -> ManualPartitionPlanBudgetView:
    return ManualPartitionPlanBudgetView(
        code=item.code,
        name_text=item.name,
        ceiling=format(item.ceiling, ".2f"),
        feature_name_text=item.feature_name,
        timezone_text=truncate(item.timezone, 64),
        description_text=item.description,
        category=item.category,
        source=item.source,
        owner_id_text=truncate(item.owner_id, 40),
        column=truncate(item.column, 120),
        status_label=f"{item.status}".upper(),
    )


def to_manual_partition_plan_budget_views(
    items: list[ManualPartitionPlanBudget],
) -> list[ManualPartitionPlanBudgetView]:
    views: list[ManualPartitionPlanBudgetView] = []
    for item in items:
        views.append(to_manual_partition_plan_budget_view(item))
    return views


def sum_manual_partition_plan_budget_view(view: ManualPartitionPlanBudgetView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class ManualPartitionPlanBudgetReport:
    """Totals of manual partition plan budgets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_manual_partition_plan_budget_report(
    title: str,
    items: list[ManualPartitionPlanBudget],
    clock: Clock,
) -> ManualPartitionPlanBudgetReport:
    groups: dict[str, list[ManualPartitionPlanBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualPartitionPlanBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualPartitionPlanBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualPartitionPlanBudgetCoordinator:
    """Moves manual partition plan budgets through their life cycle and keeps a journal of what it did."""

    store: ManualPartitionPlanBudgetStore
    validator: ManualPartitionPlanBudgetValidator
    clock: Clock
    journal: list[str]
    engine: ManualPartitionPlanBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual partition plan budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualPartitionPlanBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual partition plan budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualPartitionPlanBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual partition plan budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_manual_partition_plan_budget_coordinator(
    store: ManualPartitionPlanBudgetStore,
    clock: Clock,
) -> ManualPartitionPlanBudgetCoordinator:
    return ManualPartitionPlanBudgetCoordinator(
        store=store,
        validator=default_manual_partition_plan_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_partition_plan_budget_engine(),
    )


def merge_manual_partition_plan_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_partition_plan_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def manual_partition_plan_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1184.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1184.0:
            break
        spent += amount
        accepted += 1
    return accepted
