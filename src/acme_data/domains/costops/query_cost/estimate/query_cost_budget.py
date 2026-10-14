"""Query cost budgets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostBudgetStatus(StrEnum):
    """Where a query cost budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryCostBudget:
    """A query cost budget as the query cost team keeps it."""

    code: str
    name: str
    window_days: int
    row_count: int
    category: str
    ends_at: int
    version: int
    segment: str
    label: str
    status: QueryCostBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostBudgetStatus) -> bool:
        match self.status:
            case QueryCostBudgetStatus.REQUESTED:
                return next_ == QueryCostBudgetStatus.GRANTED or next_ == QueryCostBudgetStatus.EXPIRED
            case QueryCostBudgetStatus.GRANTED:
                return next_ == QueryCostBudgetStatus.REVOKED
            case QueryCostBudgetStatus.REVOKED:
                return next_ == QueryCostBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: QueryCostBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(float(self.ends_at) + float(self.window_days), 2)

    def copy(self) -> QueryCostBudget:
        return QueryCostBudget(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            row_count=self.row_count,
            category=self.category,
            ends_at=self.ends_at,
            version=self.version,
            segment=self.segment,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_query_cost_budget(code: str, name: str) -> QueryCostBudget:
    """Starts a query cost budget in status requested."""
    return QueryCostBudget(
        code=code,
        name=name,
        window_days=0,
        row_count=0,
        category="",
        ends_at=0,
        version=0,
        segment="",
        label="",
        status=QueryCostBudgetStatus.REQUESTED,
    )


class QueryCostBudgetRule(Protocol):
    """A rule a query cost budget must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostBudget) -> list[str]: ...


@dataclass
class QueryCostBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryCostBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class QueryCostBudgetRequiredNameRule:
    message: str

    def check(self, item: QueryCostBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostBudgetWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostBudget) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostBudgetCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostBudgetValidator:
    """Runs every rule of a query cost budget."""

    rules: list[QueryCostBudgetRule]

    def validate(self, item: QueryCostBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_budget_validator() -> QueryCostBudgetValidator:
    return QueryCostBudgetValidator(
        rules=[QueryCostBudgetAllowedCodeRule(allowed=["primary", "legacy", "fallback"]), QueryCostBudgetRequiredNameRule(message="query cost budget needs this field"), QueryCostBudgetWindowDaysRangeRule(min=32, max=3600), QueryCostBudgetCodeLengthRule(max_length=16)],
    )


class QueryCostBudgetStep(Protocol):
    """One step of the query cost budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostBudget, value: float) -> float: ...


@dataclass
class MinimumQueryCostBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostBudgetRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: QueryCostBudget, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CapQueryCostBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryQueryCostBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: QueryCostBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryCostBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryCostBudgetEngine:
    """Runs the query cost budget steps in order and keeps a trace of each."""

    steps: list[QueryCostBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryCostBudget) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[QueryCostBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_cost_budget_engine() -> QueryCostBudgetEngine:
    return QueryCostBudgetEngine(
        steps=[MinimumQueryCostBudgetAdjuster(minimum=2.1), QueryCostBudgetRowCountOffsetAdjuster(weight=0.14), CapQueryCostBudgetAdjuster(cap=46636.0), CategoryQueryCostBudgetAdjuster(factors={"east": 0.82, "online": 0.82}), TieredQueryCostBudgetAdjuster(bounds=[1795.0, 3278.0, 4113.0, 4133.0], rates=[1.0, 0.99, 0.85, 1.19])],
        trace=[],
        floor=0.3,
        ceiling=14208.9,
    )


@dataclass
class QueryCostBudgetView:
    """How screens and exports show a query cost budget."""

    code_text: str
    name: str
    window_days: str
    row_count: str
    category_text: str
    ends_at: str
    version: str
    segment: str
    label: str
    status_label: str


def to_query_cost_budget_view(item: QueryCostBudget) -> QueryCostBudgetView:
    return QueryCostBudgetView(
        code_text=item.code,
        name=item.name,
        window_days=str(item.window_days),
        row_count=str(item.row_count),
        category_text=truncate(item.category, 80),
        ends_at=str(item.ends_at),
        version=str(item.version),
        segment=item.segment,
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_budget_views(items: list[QueryCostBudget]) -> list[QueryCostBudgetView]:
    views: list[QueryCostBudgetView] = []
    for item in items:
        views.append(to_query_cost_budget_view(item))
    return views


def sum_query_cost_budget_view(view: QueryCostBudgetView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_row_count = int(view.row_count)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_window_days) + float(parsed_row_count) + float(parsed_ends_at)


@dataclass
class QueryCostBudgetReport:
    """Totals of query cost budgets by category."""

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


def build_query_cost_budget_report(title: str, items: list[QueryCostBudget], clock: Clock) -> QueryCostBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_cost_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_query_cost_budget(score: float) -> str:
    """Names the band a query cost budget score falls in."""
    if score < 72.4:
        return "elevated"
    if score < 74.8:
        return "minimal"
    return "medium"


def merge_query_cost_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
