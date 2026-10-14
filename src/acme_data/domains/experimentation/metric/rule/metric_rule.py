"""Metric rules: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.plan.analysis_plan import AnalysisPlan, classify_analysis_plan
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricRuleStatus(StrEnum):
    """Where a metric rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MetricRule:
    """The record of a metric rule and its current status."""

    code: str
    name: str
    amount: float
    country: str
    feature_name: str
    status: MetricRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MetricRuleStatus) -> bool:
        match self.status:
            case MetricRuleStatus.PROPOSED:
                match next_:
                    case MetricRuleStatus.APPROVED | MetricRuleStatus.WITHDRAWN:
                        return True
                return False
            case MetricRuleStatus.APPROVED:
                return next_ == MetricRuleStatus.REJECTED or next_ == MetricRuleStatus.WITHDRAWN
            case MetricRuleStatus.REJECTED:
                match next_:
                    case MetricRuleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MetricRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> MetricRule:
        return MetricRule(
            code=self.code,
            name=self.name,
            amount=self.amount,
            country=self.country,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_metric_rule(code: str, name: str) -> MetricRule:
    """Starts a metric rule in status proposed."""
    return MetricRule(
        code=code,
        name=name,
        amount=0.0,
        country="",
        feature_name="",
        status=MetricRuleStatus.PROPOSED,
    )


class MetricRuleRule(Protocol):
    """A rule a metric rule must pass. Check returns its problems, or none."""

    def check(self, item: MetricRule) -> list[str]: ...


@dataclass
class MetricRuleRequiredFeatureNameRule:
    message: str

    def check(self, item: MetricRule) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricRuleRequiredNameRule:
    message: str

    def check(self, item: MetricRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricRuleAmountRangeRule:
    min: float
    max: float

    def check(self, item: MetricRule) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricRuleNameLengthRule:
    max_length: int

    def check(self, item: MetricRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricRuleRequiredCodeRule:
    message: str

    def check(self, item: MetricRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricRuleValidator:
    """Runs every rule of a metric rule."""

    rules: list[MetricRuleRule]

    def validate(self, item: MetricRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_rule_validator() -> MetricRuleValidator:
    return MetricRuleValidator(
        rules=[MetricRuleRequiredFeatureNameRule(message="metric rule needs an entry"), MetricRuleRequiredNameRule(message="metric rule needs this field"), MetricRuleAmountRangeRule(min=8.9, max=2866.2), MetricRuleNameLengthRule(max_length=64), MetricRuleRequiredCodeRule(message="metric rule needs an entry")],
    )


@dataclass
class MetricRuleView:
    """How screens and exports show a metric rule."""

    code_text: str
    name: str
    amount: str
    country: str
    feature_name: str
    status_label: str


def to_metric_rule_view(item: MetricRule) -> MetricRuleView:
    return MetricRuleView(
        code_text=truncate(item.code, 120),
        name=item.name,
        amount=format(item.amount, ".2f"),
        country=item.country,
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_metric_rule_views(items: list[MetricRule]) -> list[MetricRuleView]:
    views: list[MetricRuleView] = []
    for item in items:
        views.append(to_metric_rule_view(item))
    return views


def sum_metric_rule_view(view: MetricRuleView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def probe_metric_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_metric_rule_code(code: str) -> str:
    """Puts a metric rule code in its canonical MR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MR-"):
        return clean
    return f"MR-{clean.replace(' ', '-')}"


def metric_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_analysis_plans_for_rule(items: list[AnalysisPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_metric_rules_from_plan(items: list[AnalysisPlan]) -> list[MetricRule]:
    out: list[MetricRule] = []
    for item in items:
        derived = new_metric_rule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_metric_rule(item: MetricRule) -> str:
    return classify_analysis_plan(item.measured_value())
