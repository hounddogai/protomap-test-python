"""Regional metric plans: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.mapping.strict_analysis_proposal import (
    StrictAnalysisProposal,
    normalize_strict_analysis_proposal_code,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalMetricPlanStatus(StrEnum):
    """Where a regional metric plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalMetricPlan:
    """One regional metric plan, with what the planners need to act on it."""

    code: str
    name: str
    owner_team: str
    null_ratio: float
    ceiling: float
    sample_rate: float
    watermark: int
    external_ref: str
    sequence: int
    status: RegionalMetricPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricPlanStatus) -> bool:
        match self.status:
            case RegionalMetricPlanStatus.CREATED:
                return next_ == RegionalMetricPlanStatus.VALIDATED or next_ == RegionalMetricPlanStatus.RETIRED
            case RegionalMetricPlanStatus.VALIDATED:
                match next_:
                    case RegionalMetricPlanStatus.PUBLISHED:
                        return True
                return False
            case RegionalMetricPlanStatus.PUBLISHED:
                return next_ == RegionalMetricPlanStatus.RETIRED
        return False

    def move_to(self, next_: RegionalMetricPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(self.sample_rate + float(self.sequence), 2)

    def copy(self) -> RegionalMetricPlan:
        return RegionalMetricPlan(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            null_ratio=self.null_ratio,
            ceiling=self.ceiling,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            external_ref=self.external_ref,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_metric_plan(code: str, name: str) -> RegionalMetricPlan:
    """Starts a regional metric plan in status created."""
    return RegionalMetricPlan(
        code=code,
        name=name,
        owner_team="",
        null_ratio=0.0,
        ceiling=0.0,
        sample_rate=0.0,
        watermark=0,
        external_ref="",
        sequence=0,
        status=RegionalMetricPlanStatus.CREATED,
    )


class RegionalMetricPlanRule(Protocol):
    """A rule a regional metric plan must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricPlan) -> list[str]: ...


@dataclass
class RegionalMetricPlanRequiredCodeRule:
    message: str

    def check(self, item: RegionalMetricPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricPlanNameLengthRule:
    max_length: int

    def check(self, item: RegionalMetricPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricPlanCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMetricPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricPlanValidator:
    """Runs every rule of a regional metric plan."""

    rules: list[RegionalMetricPlanRule]

    def validate(self, item: RegionalMetricPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMetricPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_plan_validator() -> RegionalMetricPlanValidator:
    return RegionalMetricPlanValidator(
        rules=[RegionalMetricPlanRequiredCodeRule(message="regional metric plan needs an entry"), RegionalMetricPlanNameLengthRule(max_length=1000), RegionalMetricPlanCodeLengthRule(max_length=3600)],
    )


class RegionalMetricPlanModifier(Protocol):
    """One step of the regional metric plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMetricPlan, value: float) -> float: ...


@dataclass
class PercentRegionalMetricPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalMetricPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalMetricPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMetricPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamRegionalMetricPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RegionalMetricPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalMetricPlanEngine:
    """Runs the regional metric plan steps in order and keeps a trace of each."""

    steps: list[RegionalMetricPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalMetricPlan) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[RegionalMetricPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_metric_plan_engine() -> RegionalMetricPlanEngine:
    return RegionalMetricPlanEngine(
        steps=[PercentRegionalMetricPlanAdjuster(percent=-2.6), RoundingRegionalMetricPlanAdjuster(step=0.25), OwnerTeamRegionalMetricPlanAdjuster(factors={"north": 1.11, "central": 0.72})],
        trace=[],
        floor=1.0,
        ceiling=55612.4,
    )


def classify_regional_metric_plan(score: float) -> str:
    """Names the band a regional metric plan score falls in."""
    if score < 9.4:
        return "critical"
    if score < 43.7:
        return "ok"
    if score < 77.1:
        return "minimal"
    if score < 95.7:
        return "elevated"
    return "watch"


def regional_metric_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74951.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74951.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_analysis_proposals_for_plan(items: list[StrictAnalysisProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_regional_metric_plans_from_proposal(items: list[StrictAnalysisProposal]) -> list[RegionalMetricPlan]:
    out: list[RegionalMetricPlan] = []
    for item in items:
        derived = new_regional_metric_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_regional_metric_plan(item: RegionalMetricPlan) -> str:
    return normalize_strict_analysis_proposal_code(item.code)
