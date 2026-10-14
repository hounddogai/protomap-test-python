"""Strict join path budgets: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.template.lenient_measure_policy import (
    LenientMeasurePolicy,
    lenient_measure_policy_weight,
)
from acme_data.domains.semantic.query_plan.snapshot.batched_query_plan_snapshot import (
    BatchedQueryPlanSnapshot,
    batched_query_plan_snapshot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictJoinPathBudgetStatus(StrEnum):
    """Where a strict join path budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictJoinPathBudget:
    """A strict join path budget as the join path team keeps it."""

    code: str
    name: str
    phone: str
    ratio: float
    feature_name: str
    status: StrictJoinPathBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictJoinPathBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictJoinPathBudgetStatus) -> bool:
        match self.status:
            case StrictJoinPathBudgetStatus.REQUESTED:
                match next_:
                    case StrictJoinPathBudgetStatus.REVOKED:
                        return True
                return False
            case StrictJoinPathBudgetStatus.GRANTED:
                match next_:
                    case StrictJoinPathBudgetStatus.REVOKED:
                        return True
                return False
            case StrictJoinPathBudgetStatus.REVOKED:
                return next_ == StrictJoinPathBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: StrictJoinPathBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict join path budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> StrictJoinPathBudget:
        return StrictJoinPathBudget(
            code=self.code,
            name=self.name,
            phone=self.phone,
            ratio=self.ratio,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_join_path_budget(code: str, name: str) -> StrictJoinPathBudget:
    """Starts a strict join path budget in status requested."""
    return StrictJoinPathBudget(
        code=code,
        name=name,
        phone="",
        ratio=0.0,
        feature_name="",
        status=StrictJoinPathBudgetStatus.REQUESTED,
    )


class StrictJoinPathBudgetRule(Protocol):
    """A rule a strict join path budget must pass. Check returns its problems, or none."""

    def check(self, item: StrictJoinPathBudget) -> list[str]: ...


@dataclass
class StrictJoinPathBudgetNameLengthRule:
    max_length: int

    def check(self, item: StrictJoinPathBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictJoinPathBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: StrictJoinPathBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class StrictJoinPathBudgetRequiredFeatureNameRule:
    message: str

    def check(self, item: StrictJoinPathBudget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictJoinPathBudgetValidator:
    """Runs every rule of a strict join path budget."""

    rules: list[StrictJoinPathBudgetRule]

    def validate(self, item: StrictJoinPathBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictJoinPathBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictJoinPathBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_join_path_budget_validator() -> StrictJoinPathBudgetValidator:
    return StrictJoinPathBudgetValidator(
        rules=[StrictJoinPathBudgetNameLengthRule(max_length=86400), StrictJoinPathBudgetAllowedNameRule(allowed=["seasonal", "scheduled", "seasonal"]), StrictJoinPathBudgetRequiredFeatureNameRule(message="strict join path budget needs this field")],
    )


class StrictJoinPathBudgetAdjuster(Protocol):
    """One step of the strict join path budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictJoinPathBudget, value: float) -> float: ...


@dataclass
class TieredStrictJoinPathBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictJoinPathBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictJoinPathBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictJoinPathBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictJoinPathBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictJoinPathBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictJoinPathBudgetEngine:
    """Runs the strict join path budget steps in order and keeps a trace of each."""

    steps: list[StrictJoinPathBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictJoinPathBudget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictJoinPathBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_join_path_budget_engine() -> StrictJoinPathBudgetEngine:
    return StrictJoinPathBudgetEngine(
        steps=[TieredStrictJoinPathBudgetAdjuster(bounds=[895.0, 4212.0], rates=[0.94, 1.02]), MinimumStrictJoinPathBudgetAdjuster(minimum=10.7), PercentStrictJoinPathBudgetAdjuster(percent=17.6)],
        trace=[],
        floor=1.8,
        ceiling=98983.5,
    )


@dataclass
class StrictJoinPathBudgetReport:
    """Totals of strict join path budgets by name."""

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


def build_strict_join_path_budget_report(
    title: str,
    items: list[StrictJoinPathBudget],
    clock: Clock,
) -> StrictJoinPathBudgetReport:
    groups: dict[str, list[StrictJoinPathBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictJoinPathBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictJoinPathBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_join_path_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_join_path_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_join_path_budget_code(code: str) -> str:
    """Puts a strict join path budget code in its canonical SJPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SJPB-"):
        return clean
    return f"SJPB-{clean.replace(' ', '-')}"


def summarize_batched_query_plan_snapshots_for_budget(items: list[BatchedQueryPlanSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_strict_join_path_budgets_from_snapshot(
    items: list[BatchedQueryPlanSnapshot],
) -> list[StrictJoinPathBudget]:
    out: list[StrictJoinPathBudget] = []
    for item in items:
        derived = new_strict_join_path_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_strict_join_path_budget(item: StrictJoinPathBudget) -> str:
    return batched_query_plan_snapshot_bucket(item.measured_value())


def summarize_lenient_measure_policies_for_budget(items: list[LenientMeasurePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_strict_join_path_budgets_from_policy(items: list[LenientMeasurePolicy]) -> list[StrictJoinPathBudget]:
    out: list[StrictJoinPathBudget] = []
    for item in items:
        derived = new_strict_join_path_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_strict_join_path_budget(item: StrictJoinPathBudget) -> float:
    return lenient_measure_policy_weight(1, True)
