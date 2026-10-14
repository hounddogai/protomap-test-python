"""Batched rule set templates: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.budget.expectation_threshold import (
    ExpectationThreshold,
    expectation_threshold_bucket,
)
from acme_data.domains.quality.quarantine.variance.adaptive_quarantine_policy import (
    adaptive_quarantine_policy_bucket,
)
from acme_data.domains.quality.quarantine.variance.quarantine_variance import QuarantineVariance
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedRuleSetTemplateStatus(StrEnum):
    """Where a batched rule set template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedRuleSetTemplate:
    """One batched rule set template, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    attributes: dict[str, str]
    label: str
    checksum: str
    amount: float
    notes: str
    status: BatchedRuleSetTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRuleSetTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedRuleSetTemplateStatus) -> bool:
        match self.status:
            case BatchedRuleSetTemplateStatus.IDLE:
                return next_ == BatchedRuleSetTemplateStatus.READY or next_ == BatchedRuleSetTemplateStatus.DRAINING
            case BatchedRuleSetTemplateStatus.WARMING:
                match next_:
                    case BatchedRuleSetTemplateStatus.STOPPED:
                        return True
                return False
            case BatchedRuleSetTemplateStatus.READY:
                return next_ == BatchedRuleSetTemplateStatus.DRAINING or next_ == BatchedRuleSetTemplateStatus.STOPPED
            case BatchedRuleSetTemplateStatus.DRAINING:
                match next_:
                    case BatchedRuleSetTemplateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRuleSetTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched rule set template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.margin + self.amount, 2)

    def copy(self) -> BatchedRuleSetTemplate:
        return BatchedRuleSetTemplate(
            code=self.code,
            name=self.name,
            margin=self.margin,
            attributes=self.attributes,
            label=self.label,
            checksum=self.checksum,
            amount=self.amount,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_rule_set_template(code: str, name: str) -> BatchedRuleSetTemplate:
    """Starts a batched rule set template in status idle."""
    return BatchedRuleSetTemplate(
        code=code,
        name=name,
        margin=0.0,
        attributes={},
        label="",
        checksum="",
        amount=0.0,
        notes="",
        status=BatchedRuleSetTemplateStatus.IDLE,
    )


class BatchedRuleSetTemplateRule(Protocol):
    """A rule a batched rule set template must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRuleSetTemplate) -> list[str]: ...


@dataclass
class BatchedRuleSetTemplateAmountRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRuleSetTemplate) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class BatchedRuleSetTemplateRequiredCodeRule:
    message: str

    def check(self, item: BatchedRuleSetTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRuleSetTemplateMarginRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRuleSetTemplate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class BatchedRuleSetTemplateRequiredChecksumRule:
    message: str

    def check(self, item: BatchedRuleSetTemplate) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRuleSetTemplateRequiredNameRule:
    message: str

    def check(self, item: BatchedRuleSetTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRuleSetTemplateCodeLengthRule:
    max_length: int

    def check(self, item: BatchedRuleSetTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRuleSetTemplateValidator:
    """Runs every rule of a batched rule set template."""

    rules: list[BatchedRuleSetTemplateRule]

    def validate(self, item: BatchedRuleSetTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedRuleSetTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRuleSetTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_rule_set_template_validator() -> BatchedRuleSetTemplateValidator:
    return BatchedRuleSetTemplateValidator(
        rules=[BatchedRuleSetTemplateAmountRangeRule(min=4.5, max=1281.2), BatchedRuleSetTemplateRequiredCodeRule(message="batched rule set template needs an entry"), BatchedRuleSetTemplateMarginRangeRule(min=2.6, max=1133.8), BatchedRuleSetTemplateRequiredChecksumRule(message="batched rule set template needs a value"), BatchedRuleSetTemplateRequiredNameRule(message="batched rule set template needs an entry"), BatchedRuleSetTemplateCodeLengthRule(max_length=32)],
    )


class BatchedRuleSetTemplateAdjuster(Protocol):
    """One step of the batched rule set template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRuleSetTemplate, value: float) -> float: ...


@dataclass
class PercentBatchedRuleSetTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRuleSetTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedRuleSetTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRuleSetTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedRuleSetTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRuleSetTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedRuleSetTemplateEngine:
    """Runs the batched rule set template steps in order and keeps a trace of each."""

    steps: list[BatchedRuleSetTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedRuleSetTemplate) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[BatchedRuleSetTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_rule_set_template_engine() -> BatchedRuleSetTemplateEngine:
    return BatchedRuleSetTemplateEngine(
        steps=[PercentBatchedRuleSetTemplateAdjuster(percent=15.7), TieredBatchedRuleSetTemplateAdjuster(bounds=[5325.0, 6746.0], rates=[1.0, 1.15]), RoundingBatchedRuleSetTemplateAdjuster(step=0.25)],
        trace=[],
        floor=2.2,
        ceiling=57486.0,
    )


@dataclass
class BatchedRuleSetTemplateView:
    """How screens and exports show a batched rule set template."""

    code_text: str
    name: str
    margin_text: str
    label: str
    checksum: str
    amount: str
    notes: str
    status_label: str


def to_batched_rule_set_template_view(item: BatchedRuleSetTemplate) -> BatchedRuleSetTemplateView:
    return BatchedRuleSetTemplateView(
        code_text=item.code,
        name=item.name,
        margin_text=format(item.margin, ".2f"),
        label=truncate(item.label, 64),
        checksum=truncate(item.checksum, 64),
        amount=format(item.amount, ".2f"),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_batched_rule_set_template_views(items: list[BatchedRuleSetTemplate]) -> list[BatchedRuleSetTemplateView]:
    views: list[BatchedRuleSetTemplateView] = []
    for item in items:
        views.append(to_batched_rule_set_template_view(item))
    return views


def sum_batched_rule_set_template_view(view: BatchedRuleSetTemplateView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_amount = float(view.amount)
    return parsed_margin + parsed_amount


def batched_rule_set_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_rule_set_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_quarantine_variances_for_template(items: list[QuarantineVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_rule_set_templates_from_variance(
    items: list[QuarantineVariance],
) -> list[BatchedRuleSetTemplate]:
    out: list[BatchedRuleSetTemplate] = []
    for item in items:
        derived = new_batched_rule_set_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_batched_rule_set_template(item: BatchedRuleSetTemplate) -> str:
    return adaptive_quarantine_policy_bucket(item.effective_total())


def summarize_expectation_thresholds_for_template(items: list[ExpectationThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_batched_rule_set_templates_from_threshold(
    items: list[ExpectationThreshold],
) -> list[BatchedRuleSetTemplate]:
    out: list[BatchedRuleSetTemplate] = []
    for item in items:
        derived = new_batched_rule_set_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_batched_rule_set_template(item: BatchedRuleSetTemplate) -> str:
    return expectation_threshold_bucket(item.effective_total())
