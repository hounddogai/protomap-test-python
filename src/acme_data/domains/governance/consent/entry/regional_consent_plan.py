"""Regional consent plans: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_schedule.tiered_masking_rule_score import (
    TieredMaskingRuleScore,
    tiered_masking_rule_score_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalConsentPlanStatus(StrEnum):
    """Where a regional consent plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalConsentPlan:
    """The record of a regional consent plan and its current status."""

    code: str
    name: str
    updated_at: int
    accuracy: float
    revision: int
    checksum: str
    duration_minutes: int
    category: str
    amount: float
    ceiling: float
    weight: float
    status: RegionalConsentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentPlanStatus) -> bool:
        match self.status:
            case RegionalConsentPlanStatus.PROPOSED:
                return next_ == RegionalConsentPlanStatus.WITHDRAWN
            case RegionalConsentPlanStatus.APPROVED:
                return next_ == RegionalConsentPlanStatus.REJECTED or next_ == RegionalConsentPlanStatus.WITHDRAWN
            case RegionalConsentPlanStatus.REJECTED:
                return next_ == RegionalConsentPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalConsentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.weight * float(self.updated_at), 2)

    def copy(self) -> RegionalConsentPlan:
        return RegionalConsentPlan(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            revision=self.revision,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            category=self.category,
            amount=self.amount,
            ceiling=self.ceiling,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_consent_plan(code: str, name: str) -> RegionalConsentPlan:
    """Starts a regional consent plan in status proposed."""
    return RegionalConsentPlan(
        code=code,
        name=name,
        updated_at=0,
        accuracy=0.0,
        revision=0,
        checksum="",
        duration_minutes=0,
        category="",
        amount=0.0,
        ceiling=0.0,
        weight=0.0,
        status=RegionalConsentPlanStatus.PROPOSED,
    )


class RegionalConsentPlanRule(Protocol):
    """A rule a regional consent plan must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsentPlan) -> list[str]: ...


@dataclass
class RegionalConsentPlanNameLengthRule:
    max_length: int

    def check(self, item: RegionalConsentPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentPlanRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalConsentPlan) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalConsentPlanCategoryLengthRule:
    max_length: int

    def check(self, item: RegionalConsentPlan) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentPlanCodePrefixRule:
    prefix: str

    def check(self, item: RegionalConsentPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalConsentPlanAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: RegionalConsentPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is duplicated"]
        return []


@dataclass
class RegionalConsentPlanRequiredChecksumRule:
    message: str

    def check(self, item: RegionalConsentPlan) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentPlanValidator:
    """Runs every rule of a regional consent plan."""

    rules: list[RegionalConsentPlanRule]

    def validate(self, item: RegionalConsentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consent_plan_validator() -> RegionalConsentPlanValidator:
    return RegionalConsentPlanValidator(
        rules=[RegionalConsentPlanNameLengthRule(max_length=64), RegionalConsentPlanRevisionRangeRule(min=3600, max=86400), RegionalConsentPlanCategoryLengthRule(max_length=80), RegionalConsentPlanCodePrefixRule(prefix="OPS"), RegionalConsentPlanAllowedCategoryRule(allowed=["fallback"]), RegionalConsentPlanRequiredChecksumRule(message="regional consent plan needs this field")],
    )


class RegionalConsentPlanFactor(Protocol):
    """One step of the regional consent plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsentPlan, value: float) -> float: ...


@dataclass
class RoundingRegionalConsentPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsentPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalConsentPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalConsentPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalConsentPlanUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RegionalConsentPlan, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapRegionalConsentPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalConsentPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalConsentPlanEngine:
    """Runs the regional consent plan steps in order and keeps a trace of each."""

    steps: list[RegionalConsentPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalConsentPlan) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConsentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_consent_plan_engine() -> RegionalConsentPlanEngine:
    return RegionalConsentPlanEngine(
        steps=[RoundingRegionalConsentPlanAdjuster(step=0.1), PercentRegionalConsentPlanAdjuster(percent=6.9), RegionalConsentPlanUpdatedAtOffsetAdjuster(weight=0.35), CapRegionalConsentPlanAdjuster(cap=38849.0)],
        trace=[],
        floor=2.0,
        ceiling=58845.8,
    )


@dataclass
class RegionalConsentPlanReport:
    """Totals of regional consent plans by category."""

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


def build_regional_consent_plan_report(
    title: str,
    items: list[RegionalConsentPlan],
    clock: Clock,
) -> RegionalConsentPlanReport:
    groups: dict[str, list[RegionalConsentPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalConsentPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RegionalConsentPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_consent_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def regional_consent_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_regional_consent_plan(score: float) -> str:
    """Names the band a regional consent plan score falls in."""
    if score < 37.8:
        return "low"
    if score < 59.7:
        return "medium"
    if score < 61.0:
        return "high"
    return "critical"


def summarize_tiered_masking_rule_scores_for_plan(items: list[TieredMaskingRuleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_regional_consent_plans_from_score(items: list[TieredMaskingRuleScore]) -> list[RegionalConsentPlan]:
    out: list[RegionalConsentPlan] = []
    for item in items:
        derived = new_regional_consent_plan(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_regional_consent_plan(item: RegionalConsentPlan) -> float:
    return tiered_masking_rule_score_weight(5, True)
