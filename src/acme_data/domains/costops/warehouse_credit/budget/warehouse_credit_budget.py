"""Warehouse credit budgets: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.preference.seasonal_warehouse_credit_notice import (
    SeasonalWarehouseCreditNotice,
)
from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_summary import (
    warehouse_credit_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditBudgetStatus(StrEnum):
    """Where a warehouse credit budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditBudget:
    """One warehouse credit budget, with what the planners need to act on it."""

    code: str
    label: str
    currency: str
    rate: float
    checksum: str
    cost: float
    priority: int
    minimum: float
    created_at: int
    archived: bool
    grace_days: int
    status: WarehouseCreditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditBudgetStatus) -> bool:
        match self.status:
            case WarehouseCreditBudgetStatus.DRAFT:
                match next_:
                    case WarehouseCreditBudgetStatus.SUSPENDED:
                        return True
                return False
            case WarehouseCreditBudgetStatus.PENDING:
                return next_ == WarehouseCreditBudgetStatus.SUSPENDED or next_ == WarehouseCreditBudgetStatus.CLOSED
            case WarehouseCreditBudgetStatus.ACTIVE:
                match next_:
                    case WarehouseCreditBudgetStatus.SUSPENDED:
                        return True
                return False
            case WarehouseCreditBudgetStatus.SUSPENDED:
                match next_:
                    case WarehouseCreditBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(self.rate * self.minimum, 2)

    def copy(self) -> WarehouseCreditBudget:
        return WarehouseCreditBudget(
            code=self.code,
            label=self.label,
            currency=self.currency,
            rate=self.rate,
            checksum=self.checksum,
            cost=self.cost,
            priority=self.priority,
            minimum=self.minimum,
            created_at=self.created_at,
            archived=self.archived,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_budget(code: str, label: str) -> WarehouseCreditBudget:
    """Starts a warehouse credit budget in status draft."""
    return WarehouseCreditBudget(
        code=code,
        label=label,
        currency="",
        rate=0.0,
        checksum="",
        cost=0.0,
        priority=0,
        minimum=0.0,
        created_at=0,
        archived=False,
        grace_days=0,
        status=WarehouseCreditBudgetStatus.DRAFT,
    )


class WarehouseCreditBudgetRule(Protocol):
    """A rule a warehouse credit budget must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditBudget) -> list[str]: ...


@dataclass
class WarehouseCreditBudgetRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditBudgetCostRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditBudget) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditBudgetChecksumLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditBudget) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditBudgetCurrencyLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditBudget) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditBudgetArchivedGuardRule:
    limit: float

    def check(self, item: WarehouseCreditBudget) -> list[str]:
        if item.archived and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class WarehouseCreditBudgetLabelLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditBudgetValidator:
    """Runs every rule of a warehouse credit budget."""

    rules: list[WarehouseCreditBudgetRule]

    def validate(self, item: WarehouseCreditBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_budget_validator() -> WarehouseCreditBudgetValidator:
    return WarehouseCreditBudgetValidator(
        rules=[WarehouseCreditBudgetRequiredCodeRule(message="warehouse credit budget needs an entry"), WarehouseCreditBudgetCostRangeRule(min=6.9, max=1819.5), WarehouseCreditBudgetChecksumLengthRule(max_length=3600), WarehouseCreditBudgetCurrencyLengthRule(max_length=86400), WarehouseCreditBudgetArchivedGuardRule(limit=6.2), WarehouseCreditBudgetLabelLengthRule(max_length=64)],
    )


class WarehouseCreditBudgetFactor(Protocol):
    """One step of the warehouse credit budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditBudget, value: float) -> float: ...


@dataclass
class LabelWarehouseCreditBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WarehouseCreditBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WarehouseCreditBudgetCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: WarehouseCreditBudget, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class CapWarehouseCreditBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWarehouseCreditBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWarehouseCreditBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditBudgetEngine:
    """Runs the warehouse credit budget steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditBudget) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_budget_engine(flags: Registry) -> WarehouseCreditBudgetEngine:
    return WarehouseCreditBudgetEngine(
        steps=[LabelWarehouseCreditBudgetAdjuster(factors={"online": 0.87, "central": 0.77}), WarehouseCreditBudgetCreatedAtOffsetAdjuster(weight=0.55), CapWarehouseCreditBudgetAdjuster(cap=23748.0), PercentWarehouseCreditBudgetAdjuster(percent=23.7), TieredWarehouseCreditBudgetAdjuster(bounds=[6424.0, 7005.0, 7371.0, 7897.0], rates=[0.91, 0.96, 1.03, 1.02]), FlaggedWarehouseCreditBudgetAdjuster(flags=flags, flag="warehouse-credit-budget-regional", percent=6.9)],
        trace=[],
        floor=0.1,
        ceiling=60617.4,
    )


@dataclass
class WarehouseCreditBudgetView:
    """How screens and exports show a warehouse credit budget."""

    code: str
    label_text: str
    currency: str
    rate: str
    checksum: str
    cost: str
    priority_text: str
    minimum: str
    created_at_text: str
    archived: str
    grace_days: str
    status_label: str


def to_warehouse_credit_budget_view(item: WarehouseCreditBudget) -> WarehouseCreditBudgetView:
    return WarehouseCreditBudgetView(
        code=item.code,
        label_text=item.label,
        currency=item.currency,
        rate=format(item.rate, ".2f"),
        checksum=item.checksum,
        cost=format(item.cost, ".2f"),
        priority_text=str(item.priority),
        minimum=format(item.minimum, ".2f"),
        created_at_text=str(item.created_at),
        archived=f"{item.archived}",
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_budget_views(items: list[WarehouseCreditBudget]) -> list[WarehouseCreditBudgetView]:
    views: list[WarehouseCreditBudgetView] = []
    for item in items:
        views.append(to_warehouse_credit_budget_view(item))
    return views


def sum_warehouse_credit_budget_view(view: WarehouseCreditBudgetView) -> float:
    parsed_rate = float(view.rate)
    parsed_cost = float(view.cost)
    parsed_priority = int(view.priority_text)
    return parsed_rate + parsed_cost + float(parsed_priority)


@dataclass
class WarehouseCreditBudgetReport:
    """Totals of warehouse credit budgets by label."""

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


def build_warehouse_credit_budget_report(
    title: str,
    items: list[WarehouseCreditBudget],
    clock: Clock,
) -> WarehouseCreditBudgetReport:
    groups: dict[str, list[WarehouseCreditBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return WarehouseCreditBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_warehouse_credit_budget_code(code: str) -> str:
    """Puts a warehouse credit budget code in its canonical WCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCB-"):
        return clean
    return f"WCB-{clean.replace(' ', '-')}"


def warehouse_credit_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71934.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71934.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_warehouse_credit_budget(score: float) -> str:
    """Names the band a warehouse credit budget score falls in."""
    if score < 65.8:
        return "high"
    if score < 98.1:
        return "medium"
    return "low"


def summarize_seasonal_warehouse_credit_notices_for_budget(
    items: list[SeasonalWarehouseCreditNotice],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_warehouse_credit_budgets_from_notice(
    items: list[SeasonalWarehouseCreditNotice],
) -> list[WarehouseCreditBudget]:
    out: list[WarehouseCreditBudget] = []
    for item in items:
        derived = new_warehouse_credit_budget(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_warehouse_credit_budget(item: WarehouseCreditBudget) -> str:
    return warehouse_credit_summary_bucket(item.effective_volume())
