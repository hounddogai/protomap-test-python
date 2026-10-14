"""Adaptive warehouse credit budgets: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveWarehouseCreditBudgetStatus(StrEnum):
    """Where a adaptive warehouse credit budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveWarehouseCreditBudget:
    """The record of a adaptive warehouse credit budget and its current status."""

    code: str
    name: str
    watermark: int
    reviewer: str
    timezone: str
    capacity: int
    attributes: dict[str, str]
    status: AdaptiveWarehouseCreditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveWarehouseCreditBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveWarehouseCreditBudgetStatus) -> bool:
        match self.status:
            case AdaptiveWarehouseCreditBudgetStatus.PROPOSED:
                return next_ == AdaptiveWarehouseCreditBudgetStatus.APPROVED or next_ == AdaptiveWarehouseCreditBudgetStatus.WITHDRAWN
            case AdaptiveWarehouseCreditBudgetStatus.APPROVED:
                match next_:
                    case AdaptiveWarehouseCreditBudgetStatus.REJECTED | AdaptiveWarehouseCreditBudgetStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveWarehouseCreditBudgetStatus.REJECTED:
                match next_:
                    case AdaptiveWarehouseCreditBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveWarehouseCreditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive warehouse credit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.capacity) * float(self.watermark), 2)

    def copy(self) -> AdaptiveWarehouseCreditBudget:
        return AdaptiveWarehouseCreditBudget(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            reviewer=self.reviewer,
            timezone=self.timezone,
            capacity=self.capacity,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_warehouse_credit_budget(code: str, name: str) -> AdaptiveWarehouseCreditBudget:
    """Starts a adaptive warehouse credit budget in status proposed."""
    return AdaptiveWarehouseCreditBudget(
        code=code,
        name=name,
        watermark=0,
        reviewer="",
        timezone="",
        capacity=0,
        attributes={},
        status=AdaptiveWarehouseCreditBudgetStatus.PROPOSED,
    )


class AdaptiveWarehouseCreditBudgetRule(Protocol):
    """A rule a adaptive warehouse credit budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveWarehouseCreditBudget) -> list[str]: ...


@dataclass
class AdaptiveWarehouseCreditBudgetRequiredNameRule:
    message: str

    def check(self, item: AdaptiveWarehouseCreditBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveWarehouseCreditBudgetCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveWarehouseCreditBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveWarehouseCreditBudgetCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveWarehouseCreditBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveWarehouseCreditBudgetValidator:
    """Runs every rule of a adaptive warehouse credit budget."""

    rules: list[AdaptiveWarehouseCreditBudgetRule]

    def validate(self, item: AdaptiveWarehouseCreditBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveWarehouseCreditBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveWarehouseCreditBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_warehouse_credit_budget_validator() -> AdaptiveWarehouseCreditBudgetValidator:
    return AdaptiveWarehouseCreditBudgetValidator(
        rules=[AdaptiveWarehouseCreditBudgetRequiredNameRule(message="adaptive warehouse credit budget needs an entry"), AdaptiveWarehouseCreditBudgetCodeLengthRule(max_length=255), AdaptiveWarehouseCreditBudgetCodePrefixRule(prefix="REF")],
    )


@dataclass
class AdaptiveWarehouseCreditBudgetView:
    """How screens and exports show a adaptive warehouse credit budget."""

    code: str
    name: str
    watermark: str
    reviewer: str
    timezone: str
    capacity: str
    status_label: str


def to_adaptive_warehouse_credit_budget_view(
    item: AdaptiveWarehouseCreditBudget,
) -> AdaptiveWarehouseCreditBudgetView:
    return AdaptiveWarehouseCreditBudgetView(
        code=item.code,
        name=item.name,
        watermark=str(item.watermark),
        reviewer=item.reviewer,
        timezone=item.timezone,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_warehouse_credit_budget_views(
    items: list[AdaptiveWarehouseCreditBudget],
) -> list[AdaptiveWarehouseCreditBudgetView]:
    views: list[AdaptiveWarehouseCreditBudgetView] = []
    for item in items:
        views.append(to_adaptive_warehouse_credit_budget_view(item))
    return views


def sum_adaptive_warehouse_credit_budget_view(view: AdaptiveWarehouseCreditBudgetView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_capacity = int(view.capacity)
    return float(parsed_watermark) + float(parsed_capacity)


@dataclass
class AdaptiveWarehouseCreditBudgetReport:
    """Totals of adaptive warehouse credit budgets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_warehouse_credit_budget_report(
    title: str,
    items: list[AdaptiveWarehouseCreditBudget],
    clock: Clock,
) -> AdaptiveWarehouseCreditBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveWarehouseCreditBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_warehouse_credit_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_warehouse_credit_budget(score: float) -> str:
    """Names the band a adaptive warehouse credit budget score falls in."""
    if score < 17.2:
        return "elevated"
    if score < 60.6:
        return "watch"
    return "minimal"


def normalize_adaptive_warehouse_credit_budget_code(code: str) -> str:
    """Puts a adaptive warehouse credit budget code in its canonical AWCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AWCB-"):
        return clean
    return f"AWCB-{clean.replace(' ', '-')}"


def merge_adaptive_warehouse_credit_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
