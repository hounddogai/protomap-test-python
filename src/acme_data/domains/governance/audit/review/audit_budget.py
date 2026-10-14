"""Audit budgets: the record, its calculation, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rule.access_request_plan import (
    AccessRequestPlan,
    normalize_access_request_plan_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditBudgetStatus(StrEnum):
    """Where a audit budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AuditBudget:
    """One audit budget, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    margin: float
    created_at: int
    weight: float
    status: AuditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AuditBudgetStatus) -> bool:
        match self.status:
            case AuditBudgetStatus.CREATED:
                match next_:
                    case AuditBudgetStatus.VALIDATED | AuditBudgetStatus.PUBLISHED:
                        return True
                return False
            case AuditBudgetStatus.VALIDATED:
                return next_ == AuditBudgetStatus.RETIRED
            case AuditBudgetStatus.PUBLISHED:
                return next_ == AuditBudgetStatus.RETIRED
        return False

    def move_to(self, next_: AuditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'audit budget'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.margin + float(self.created_at), 2)

    def copy(self) -> AuditBudget:
        return AuditBudget(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            margin=self.margin,
            created_at=self.created_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_audit_budget(code: str, title: str) -> AuditBudget:
    """Starts a audit budget in status created."""
    return AuditBudget(
        code=code,
        title=title,
        owner_team="",
        margin=0.0,
        created_at=0,
        weight=0.0,
        status=AuditBudgetStatus.CREATED,
    )


class AuditBudgetAdjuster(Protocol):
    """One step of the audit budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditBudget, value: float) -> float: ...


@dataclass
class TieredAuditBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAuditBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AuditBudgetMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: AuditBudget, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FlaggedAuditBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamAuditBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AuditBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAuditBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditBudgetEngine:
    """Runs the audit budget steps in order and keeps a trace of each."""

    steps: list[AuditBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AuditBudget) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_audit_budget_engine(flags: Registry) -> AuditBudgetEngine:
    return AuditBudgetEngine(
        steps=[TieredAuditBudgetAdjuster(bounds=[1887.0, 2643.0, 7022.0], rates=[1.0, 1.08, 0.83]), MinimumAuditBudgetAdjuster(minimum=28.5), AuditBudgetMarginOffsetAdjuster(weight=1.72), FlaggedAuditBudgetAdjuster(flags=flags, flag="audit-budget-default", percent=-6.9), OwnerTeamAuditBudgetAdjuster(factors={"online": 1.23, "west": 0.78}), PercentAuditBudgetAdjuster(percent=-20.1)],
        trace=[],
        floor=1.6,
        ceiling=91742.8,
    )


@dataclass
class AuditBudgetReport:
    """Totals of audit budgets by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_audit_budget_report(title: str, items: list[AuditBudget], clock: Clock) -> AuditBudgetReport:
    groups: dict[str, list[AuditBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return AuditBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_audit_budget(score: float) -> str:
    """Names the band a audit budget score falls in."""
    if score < 29.0:
        return "minimal"
    if score < 99.4:
        return "elevated"
    return "low"


def normalize_audit_budget_code(code: str) -> str:
    """Puts a audit budget code in its canonical AB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AB-"):
        return clean
    return f"AB-{clean.replace(' ', '-')}"


def merge_audit_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def audit_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_access_request_plans_for_budget(items: list[AccessRequestPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_audit_budgets_from_plan(items: list[AccessRequestPlan]) -> list[AuditBudget]:
    out: list[AuditBudget] = []
    for item in items:
        derived = new_audit_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_audit_budget(item: AuditBudget) -> str:
    return normalize_access_request_plan_code(item.code)
