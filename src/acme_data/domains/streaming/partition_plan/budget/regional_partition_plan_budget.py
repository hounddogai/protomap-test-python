"""Regional partition plan budgets: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalPartitionPlanBudgetStatus(StrEnum):
    """Where a regional partition plan budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalPartitionPlanBudget:
    """A regional partition plan budget. Its code is unique within a tenant."""

    code: str
    title: str
    reviewer: str
    watermark: int
    updated_at: int
    sample_rate: float
    ratio: float
    status: RegionalPartitionPlanBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPartitionPlanBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalPartitionPlanBudgetStatus) -> bool:
        match self.status:
            case RegionalPartitionPlanBudgetStatus.CREATED:
                match next_:
                    case RegionalPartitionPlanBudgetStatus.RETIRED:
                        return True
                return False
            case RegionalPartitionPlanBudgetStatus.VALIDATED:
                match next_:
                    case RegionalPartitionPlanBudgetStatus.PUBLISHED | RegionalPartitionPlanBudgetStatus.RETIRED:
                        return True
                return False
            case RegionalPartitionPlanBudgetStatus.PUBLISHED:
                return next_ == RegionalPartitionPlanBudgetStatus.RETIRED
        return False

    def move_to(self, next_: RegionalPartitionPlanBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional partition plan budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(self.sample_rate - self.ratio, 2)

    def copy(self) -> RegionalPartitionPlanBudget:
        return RegionalPartitionPlanBudget(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            watermark=self.watermark,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_partition_plan_budget(code: str, title: str) -> RegionalPartitionPlanBudget:
    """Starts a regional partition plan budget in status created."""
    return RegionalPartitionPlanBudget(
        code=code,
        title=title,
        reviewer="",
        watermark=0,
        updated_at=0,
        sample_rate=0.0,
        ratio=0.0,
        status=RegionalPartitionPlanBudgetStatus.CREATED,
    )


class RegionalPartitionPlanBudgetRule(Protocol):
    """A rule a regional partition plan budget must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPartitionPlanBudget) -> list[str]: ...


@dataclass
class RegionalPartitionPlanBudgetRequiredReviewerRule:
    message: str

    def check(self, item: RegionalPartitionPlanBudget) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanBudgetRequiredCodeRule:
    message: str

    def check(self, item: RegionalPartitionPlanBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanBudgetUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalPartitionPlanBudget) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RegionalPartitionPlanBudgetValidator:
    """Runs every rule of a regional partition plan budget."""

    rules: list[RegionalPartitionPlanBudgetRule]

    def validate(self, item: RegionalPartitionPlanBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalPartitionPlanBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPartitionPlanBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_partition_plan_budget_validator() -> RegionalPartitionPlanBudgetValidator:
    return RegionalPartitionPlanBudgetValidator(
        rules=[RegionalPartitionPlanBudgetRequiredReviewerRule(message="regional partition plan budget needs an entry"), RegionalPartitionPlanBudgetRequiredCodeRule(message="regional partition plan budget needs a value"), RegionalPartitionPlanBudgetUpdatedAtRangeRule(min=64, max=3600)],
    )


class RegionalPartitionPlanBudgetStore(Protocol):
    """Keeps regional partition plan budgets by code."""

    def find(self, code: str) -> RegionalPartitionPlanBudget | None: ...

    def save(self, item: RegionalPartitionPlanBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalPartitionPlanBudget]: ...


@dataclass
class MemoryRegionalPartitionPlanBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalPartitionPlanBudget]
    order: list[str]

    def find(self, code: str) -> RegionalPartitionPlanBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalPartitionPlanBudget) -> None:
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

    def list(self) -> list[RegionalPartitionPlanBudget]:
        out: list[RegionalPartitionPlanBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_partition_plan_budget_store() -> RegionalPartitionPlanBudgetStore:
    return MemoryRegionalPartitionPlanBudgetStore(items={}, order=[])


@dataclass
class CachedRegionalPartitionPlanBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalPartitionPlanBudgetStore
    entries: dict[str, RegionalPartitionPlanBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalPartitionPlanBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalPartitionPlanBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalPartitionPlanBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalPartitionPlanBudget]:
        return self.inner.list()


def new_cached_regional_partition_plan_budget_store(
    inner: MemoryRegionalPartitionPlanBudgetStore,
    ttl: int,
    clock: Clock,
) -> RegionalPartitionPlanBudgetStore:
    return CachedRegionalPartitionPlanBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalPartitionPlanBudgetQuery:
    """Selects regional partition plan budgets. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalPartitionPlanBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalPartitionPlanBudget]) -> list[RegionalPartitionPlanBudget]:
        matched: list[RegionalPartitionPlanBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_partition_plan_budgets(
    store: RegionalPartitionPlanBudgetStore,
    query: RegionalPartitionPlanBudgetQuery,
) -> list[RegionalPartitionPlanBudget]:
    return query.apply(store.list())


class RegionalPartitionPlanBudgetStep(Protocol):
    """One step of the regional partition plan budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalPartitionPlanBudget, value: float) -> float: ...


@dataclass
class MinimumRegionalPartitionPlanBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalPartitionPlanBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalPartitionPlanBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalPartitionPlanBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalPartitionPlanBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalPartitionPlanBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalPartitionPlanBudgetWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: RegionalPartitionPlanBudget, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RoundingRegionalPartitionPlanBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalPartitionPlanBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalPartitionPlanBudgetEngine:
    """Runs the regional partition plan budget steps in order and keeps a trace of each."""

    steps: list[RegionalPartitionPlanBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalPartitionPlanBudget) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalPartitionPlanBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_partition_plan_budget_engine() -> RegionalPartitionPlanBudgetEngine:
    return RegionalPartitionPlanBudgetEngine(
        steps=[MinimumRegionalPartitionPlanBudgetAdjuster(minimum=3.5), CapRegionalPartitionPlanBudgetAdjuster(cap=28395.0), PercentRegionalPartitionPlanBudgetAdjuster(percent=0.2), RegionalPartitionPlanBudgetWatermarkOffsetAdjuster(weight=0.07), RoundingRegionalPartitionPlanBudgetAdjuster(step=5.0)],
        trace=[],
        floor=1.9,
        ceiling=95243.3,
    )


@dataclass
class RegionalPartitionPlanBudgetView:
    """How screens and exports show a regional partition plan budget."""

    code: str
    title: str
    reviewer: str
    watermark_text: str
    updated_at: str
    sample_rate: str
    ratio: str
    status_label: str


def to_regional_partition_plan_budget_view(item: RegionalPartitionPlanBudget) -> RegionalPartitionPlanBudgetView:
    return RegionalPartitionPlanBudgetView(
        code=item.code,
        title=item.title,
        reviewer=item.reviewer,
        watermark_text=str(item.watermark),
        updated_at=str(item.updated_at),
        sample_rate=format(item.sample_rate, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_partition_plan_budget_views(
    items: list[RegionalPartitionPlanBudget],
) -> list[RegionalPartitionPlanBudgetView]:
    views: list[RegionalPartitionPlanBudgetView] = []
    for item in items:
        views.append(to_regional_partition_plan_budget_view(item))
    return views


def sum_regional_partition_plan_budget_view(view: RegionalPartitionPlanBudgetView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_watermark) + float(parsed_updated_at) + parsed_sample_rate


@dataclass
class RegionalPartitionPlanBudgetReport:
    """Totals of regional partition plan budgets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_regional_partition_plan_budget_report(
    title: str,
    items: list[RegionalPartitionPlanBudget],
    clock: Clock,
) -> RegionalPartitionPlanBudgetReport:
    groups: dict[str, list[RegionalPartitionPlanBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalPartitionPlanBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RegionalPartitionPlanBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalPartitionPlanBudgetCoordinator:
    """Moves regional partition plan budgets through their life cycle and keeps a journal of what it did."""

    store: RegionalPartitionPlanBudgetStore
    validator: RegionalPartitionPlanBudgetValidator
    clock: Clock
    journal: list[str]
    engine: RegionalPartitionPlanBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalPartitionPlanBudgetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalPartitionPlanBudgetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan budget {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_partition_plan_budget_coordinator(
    store: RegionalPartitionPlanBudgetStore,
    clock: Clock,
) -> RegionalPartitionPlanBudgetCoordinator:
    return RegionalPartitionPlanBudgetCoordinator(
        store=store,
        validator=default_regional_partition_plan_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_partition_plan_budget_engine(),
    )


def regional_partition_plan_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_regional_partition_plan_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
