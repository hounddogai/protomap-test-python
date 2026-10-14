"""Domain budgets: the record, its calculation, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.policy_mapping.tag_policy_allocation import (
    tag_policy_allocation_weight,
)
from acme_data.domains.catalogops.tag_policy.policy_mapping.tag_policy_group import TagPolicyGroup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainBudgetStatus(StrEnum):
    """Where a domain budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainBudget:
    """The record of a domain budget and its current status."""

    code: str
    label: str
    ceiling: float
    capacity: int
    updated_at: int
    weight: float
    rate: float
    active: bool
    timezone: str
    status: DomainBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainBudgetStatus) -> bool:
        match self.status:
            case DomainBudgetStatus.PLANNED:
                return next_ == DomainBudgetStatus.SCHEDULED or next_ == DomainBudgetStatus.IN_PROGRESS
            case DomainBudgetStatus.SCHEDULED:
                return next_ == DomainBudgetStatus.IN_PROGRESS or next_ == DomainBudgetStatus.CANCELLED
            case DomainBudgetStatus.IN_PROGRESS:
                match next_:
                    case DomainBudgetStatus.CANCELLED:
                        return True
                return False
            case DomainBudgetStatus.COMPLETED:
                match next_:
                    case DomainBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'domain budget'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.ceiling * float(self.updated_at), 2)

    def copy(self) -> DomainBudget:
        return DomainBudget(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            capacity=self.capacity,
            updated_at=self.updated_at,
            weight=self.weight,
            rate=self.rate,
            active=self.active,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_budget(code: str, label: str) -> DomainBudget:
    """Starts a domain budget in status planned."""
    return DomainBudget(
        code=code,
        label=label,
        ceiling=0.0,
        capacity=0,
        updated_at=0,
        weight=0.0,
        rate=0.0,
        active=False,
        timezone="",
        status=DomainBudgetStatus.PLANNED,
    )


class DomainBudgetFactor(Protocol):
    """One step of the domain budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainBudget, value: float) -> float: ...


@dataclass
class MinimumDomainBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDomainBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDomainBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DomainBudgetEngine:
    """Runs the domain budget steps in order and keeps a trace of each."""

    steps: list[DomainBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainBudget) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[DomainBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_budget_engine() -> DomainBudgetEngine:
    return DomainBudgetEngine(
        steps=[MinimumDomainBudgetAdjuster(minimum=19.1), PercentDomainBudgetAdjuster(percent=-9.1), RoundingDomainBudgetAdjuster(step=1.0)],
        trace=[],
        floor=1.1,
        ceiling=28255.2,
    )


@dataclass
class DomainBudgetView:
    """How screens and exports show a domain budget."""

    code_text: str
    label: str
    ceiling: str
    capacity_text: str
    updated_at_text: str
    weight: str
    rate_text: str
    active: str
    timezone: str
    status_label: str


def to_domain_budget_view(item: DomainBudget) -> DomainBudgetView:
    return DomainBudgetView(
        code_text=item.code,
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        capacity_text=str(item.capacity),
        updated_at_text=str(item.updated_at),
        weight=format(item.weight, ".2f"),
        rate_text=format(item.rate, ".2f"),
        active=f"{item.active}",
        timezone=truncate(item.timezone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_domain_budget_views(items: list[DomainBudget]) -> list[DomainBudgetView]:
    views: list[DomainBudgetView] = []
    for item in items:
        views.append(to_domain_budget_view(item))
    return views


def sum_domain_budget_view(view: DomainBudgetView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_capacity = int(view.capacity_text)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_ceiling + float(parsed_capacity) + float(parsed_updated_at)


@dataclass
class DomainBudgetReport:
    """Totals of domain budgets by label."""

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


def build_domain_budget_report(title: str, items: list[DomainBudget], clock: Clock) -> DomainBudgetReport:
    groups: dict[str, list[DomainBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return DomainBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_domain_budget(score: float) -> str:
    """Names the band a domain budget score falls in."""
    if score < 5.1:
        return "low"
    if score < 21.2:
        return "watch"
    if score < 49.6:
        return "high"
    return "medium"


def domain_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69187.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69187.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_domain_budget_code(code: str) -> str:
    """Puts a domain budget code in its canonical DB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DB-"):
        return clean
    return f"DB-{clean.replace(' ', '-')}"


def summarize_tag_policy_groups_for_budget(items: list[TagPolicyGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_domain_budgets_from_group(items: list[TagPolicyGroup]) -> list[DomainBudget]:
    out: list[DomainBudget] = []
    for item in items:
        derived = new_domain_budget(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_domain_budget(item: DomainBudget) -> float:
    return tag_policy_allocation_weight(8, True)
