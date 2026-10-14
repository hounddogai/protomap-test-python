"""Pending snapshot budgets: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.record_item.rolling_snapshot_template import RollingSnapshotTemplate
from acme_data.domains.notebooks.snapshot.record_item.snapshot_metric import snapshot_metric_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingSnapshotBudgetStatus(StrEnum):
    """Where a pending snapshot budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingSnapshotBudget:
    """A pending snapshot budget. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    accuracy: float
    ceiling: float
    freshness_hours: int
    phone: str
    status: PendingSnapshotBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotBudgetStatus) -> bool:
        match self.status:
            case PendingSnapshotBudgetStatus.PROPOSED:
                return next_ == PendingSnapshotBudgetStatus.REJECTED or next_ == PendingSnapshotBudgetStatus.WITHDRAWN
            case PendingSnapshotBudgetStatus.APPROVED:
                return next_ == PendingSnapshotBudgetStatus.WITHDRAWN
            case PendingSnapshotBudgetStatus.REJECTED:
                return next_ == PendingSnapshotBudgetStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingSnapshotBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(float(self.freshness_hours) - self.accuracy, 2)

    def copy(self) -> PendingSnapshotBudget:
        return PendingSnapshotBudget(
            code=self.code,
            name=self.name,
            region=self.region,
            accuracy=self.accuracy,
            ceiling=self.ceiling,
            freshness_hours=self.freshness_hours,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_snapshot_budget(code: str, name: str) -> PendingSnapshotBudget:
    """Starts a pending snapshot budget in status proposed."""
    return PendingSnapshotBudget(
        code=code,
        name=name,
        region="",
        accuracy=0.0,
        ceiling=0.0,
        freshness_hours=0,
        phone="",
        status=PendingSnapshotBudgetStatus.PROPOSED,
    )


class PendingSnapshotBudgetRule(Protocol):
    """A rule a pending snapshot budget must pass. Check returns its problems, or none."""

    def check(self, item: PendingSnapshotBudget) -> list[str]: ...


@dataclass
class PendingSnapshotBudgetCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PendingSnapshotBudget) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PendingSnapshotBudgetAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingSnapshotBudget) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class PendingSnapshotBudgetPhoneLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotBudget) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotBudgetValidator:
    """Runs every rule of a pending snapshot budget."""

    rules: list[PendingSnapshotBudgetRule]

    def validate(self, item: PendingSnapshotBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingSnapshotBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSnapshotBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_snapshot_budget_validator() -> PendingSnapshotBudgetValidator:
    return PendingSnapshotBudgetValidator(
        rules=[PendingSnapshotBudgetCeilingRangeRule(min=9.6, max=222.4), PendingSnapshotBudgetAccuracyRangeRule(min=6.1, max=799.7), PendingSnapshotBudgetPhoneLengthRule(max_length=16)],
    )


class PendingSnapshotBudgetAdjuster(Protocol):
    """One step of the pending snapshot budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSnapshotBudget, value: float) -> float: ...


@dataclass
class FlaggedPendingSnapshotBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingSnapshotBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingSnapshotBudgetFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: PendingSnapshotBudget, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredPendingSnapshotBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingSnapshotBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingSnapshotBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingSnapshotBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingSnapshotBudgetEngine:
    """Runs the pending snapshot budget steps in order and keeps a trace of each."""

    steps: list[PendingSnapshotBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingSnapshotBudget) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[PendingSnapshotBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_snapshot_budget_engine(flags: Registry) -> PendingSnapshotBudgetEngine:
    return PendingSnapshotBudgetEngine(
        steps=[FlaggedPendingSnapshotBudgetAdjuster(flags=flags, flag="pending-snapshot-budget-manual", percent=-7.6), PendingSnapshotBudgetFreshnessHoursOffsetAdjuster(weight=0.62), TieredPendingSnapshotBudgetAdjuster(bounds=[2335.0, 3084.0, 3210.0, 6968.0], rates=[1.01, 0.91, 1.08, 1.16]), MinimumPendingSnapshotBudgetAdjuster(minimum=35.8)],
        trace=[],
        floor=0.9,
        ceiling=78373.1,
    )


@dataclass
class PendingSnapshotBudgetView:
    """How screens and exports show a pending snapshot budget."""

    code_text: str
    name: str
    region_text: str
    accuracy_text: str
    ceiling: str
    freshness_hours_text: str
    phone: str
    status_label: str


def to_pending_snapshot_budget_view(item: PendingSnapshotBudget) -> PendingSnapshotBudgetView:
    return PendingSnapshotBudgetView(
        code_text=item.code,
        name=truncate(item.name, 64),
        region_text=truncate(item.region, 64),
        accuracy_text=format(item.accuracy, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        phone=truncate(item.phone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_pending_snapshot_budget_views(items: list[PendingSnapshotBudget]) -> list[PendingSnapshotBudgetView]:
    views: list[PendingSnapshotBudgetView] = []
    for item in items:
        views.append(to_pending_snapshot_budget_view(item))
    return views


def sum_pending_snapshot_budget_view(view: PendingSnapshotBudgetView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_ceiling = float(view.ceiling)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_accuracy + parsed_ceiling + float(parsed_freshness_hours)


def pending_snapshot_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_snapshot_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_snapshot_templates_for_budget(items: list[RollingSnapshotTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_snapshot_budgets_from_template(
    items: list[RollingSnapshotTemplate],
) -> list[PendingSnapshotBudget]:
    out: list[PendingSnapshotBudget] = []
    for item in items:
        derived = new_pending_snapshot_budget(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_pending_snapshot_budget(item: PendingSnapshotBudget) -> float:
    return snapshot_metric_weight(9, True)
