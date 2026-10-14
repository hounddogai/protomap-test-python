"""Deployment rules: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.adjustment.evaluation_adjustment import (
    EvaluationAdjustment,
    classify_evaluation_adjustment,
)
from acme_data.domains.mlops.shadow.estimate.shadow_group import ShadowGroup
from acme_data.domains.mlops.shadow.estimate.shadow_schedule import shadow_schedule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentRuleStatus(StrEnum):
    """Where a deployment rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeploymentRule:
    """One deployment rule, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    window_days: int
    discount: float
    ceiling: float
    channel: str
    capacity: int
    drift: float
    status: DeploymentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeploymentRuleStatus) -> bool:
        match self.status:
            case DeploymentRuleStatus.PROPOSED:
                match next_:
                    case DeploymentRuleStatus.WITHDRAWN:
                        return True
                return False
            case DeploymentRuleStatus.APPROVED:
                return next_ == DeploymentRuleStatus.REJECTED or next_ == DeploymentRuleStatus.WITHDRAWN
            case DeploymentRuleStatus.REJECTED:
                return next_ == DeploymentRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeploymentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.ceiling - float(self.window_days), 2)

    def copy(self) -> DeploymentRule:
        return DeploymentRule(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            window_days=self.window_days,
            discount=self.discount,
            ceiling=self.ceiling,
            channel=self.channel,
            capacity=self.capacity,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_deployment_rule(code: str, label: str) -> DeploymentRule:
    """Starts a deployment rule in status proposed."""
    return DeploymentRule(
        code=code,
        label=label,
        owner_team="",
        window_days=0,
        discount=0.0,
        ceiling=0.0,
        channel="",
        capacity=0,
        drift=0.0,
        status=DeploymentRuleStatus.PROPOSED,
    )


class DeploymentRuleRule(Protocol):
    """A rule a deployment rule must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentRule) -> list[str]: ...


@dataclass
class DeploymentRuleRequiredChannelRule:
    message: str

    def check(self, item: DeploymentRule) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentRuleRequiredLabelRule:
    message: str

    def check(self, item: DeploymentRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentRuleRequiredOwnerTeamRule:
    message: str

    def check(self, item: DeploymentRule) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentRuleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentRule) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentRuleValidator:
    """Runs every rule of a deployment rule."""

    rules: list[DeploymentRuleRule]

    def validate(self, item: DeploymentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_rule_validator() -> DeploymentRuleValidator:
    return DeploymentRuleValidator(
        rules=[DeploymentRuleRequiredChannelRule(message="deployment rule needs this field"), DeploymentRuleRequiredLabelRule(message="deployment rule needs this field"), DeploymentRuleRequiredOwnerTeamRule(message="deployment rule needs a value"), DeploymentRuleCeilingRangeRule(min=2.1, max=4341.3)],
    )


class DeploymentRuleStep(Protocol):
    """One step of the deployment rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentRule, value: float) -> float: ...


@dataclass
class TieredDeploymentRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDeploymentRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDeploymentRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDeploymentRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentRuleEngine:
    """Runs the deployment rule steps in order and keeps a trace of each."""

    steps: list[DeploymentRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentRule) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[DeploymentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_rule_engine(flags: Registry) -> DeploymentRuleEngine:
    return DeploymentRuleEngine(
        steps=[TieredDeploymentRuleAdjuster(bounds=[15.0, 3287.0, 4874.0, 5311.0], rates=[0.97, 1.16, 1.03, 0.97]), CapDeploymentRuleAdjuster(cap=17788.0), RoundingDeploymentRuleAdjuster(step=0.1), MinimumDeploymentRuleAdjuster(minimum=45.3), FlaggedDeploymentRuleAdjuster(flags=flags, flag="deployment-rule-manual", percent=-0.6)],
        trace=[],
        floor=1.1,
        ceiling=4756.9,
    )


@dataclass
class DeploymentRuleView:
    """How screens and exports show a deployment rule."""

    code: str
    label_text: str
    owner_team_text: str
    window_days_text: str
    discount: str
    ceiling: str
    channel: str
    capacity: str
    drift: str
    status_label: str


def to_deployment_rule_view(item: DeploymentRule) -> DeploymentRuleView:
    return DeploymentRuleView(
        code=item.code,
        label_text=item.label,
        owner_team_text=truncate(item.owner_team, 40),
        window_days_text=str(item.window_days),
        discount=format(item.discount, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        channel=item.channel,
        capacity=str(item.capacity),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_rule_views(items: list[DeploymentRule]) -> list[DeploymentRuleView]:
    views: list[DeploymentRuleView] = []
    for item in items:
        views.append(to_deployment_rule_view(item))
    return views


def sum_deployment_rule_view(view: DeploymentRuleView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_discount = float(view.discount)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_window_days) + parsed_discount + parsed_ceiling


@dataclass
class DeploymentRuleReport:
    """Totals of deployment rules by owner team."""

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


def build_deployment_rule_report(title: str, items: list[DeploymentRule], clock: Clock) -> DeploymentRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def deployment_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def deployment_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_deployment_rule(score: float) -> str:
    """Names the band a deployment rule score falls in."""
    if score < 13.1:
        return "elevated"
    if score < 81.6:
        return "critical"
    return "low"


def probe_deployment_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_evaluation_adjustments_for_rule(items: list[EvaluationAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_deployment_rules_from_adjustment(items: list[EvaluationAdjustment]) -> list[DeploymentRule]:
    out: list[DeploymentRule] = []
    for item in items:
        derived = new_deployment_rule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_deployment_rule(item: DeploymentRule) -> str:
    return classify_evaluation_adjustment(item.net_load())


def summarize_shadow_groups_for_rule(items: list[ShadowGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_deployment_rules_from_group(items: list[ShadowGroup]) -> list[DeploymentRule]:
    out: list[DeploymentRule] = []
    for item in items:
        derived = new_deployment_rule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_deployment_rule(item: DeploymentRule) -> float:
    return shadow_schedule_weight(1, True)
