"""Rule set bundles: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RuleSetBundleStatus(StrEnum):
    """Where a rule set bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RuleSetBundle:
    """A rule set bundle as the rule set team keeps it."""

    code: str
    title: str
    column: str
    segment: str
    external_ref: str
    unit: str
    amount: float
    status: RuleSetBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RuleSetBundleStatus) -> bool:
        match self.status:
            case RuleSetBundleStatus.IDLE:
                return next_ == RuleSetBundleStatus.WARMING or next_ == RuleSetBundleStatus.READY
            case RuleSetBundleStatus.WARMING:
                match next_:
                    case RuleSetBundleStatus.DRAINING:
                        return True
                return False
            case RuleSetBundleStatus.READY:
                match next_:
                    case RuleSetBundleStatus.STOPPED:
                        return True
                return False
            case RuleSetBundleStatus.DRAINING:
                match next_:
                    case RuleSetBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> RuleSetBundle:
        return RuleSetBundle(
            code=self.code,
            title=self.title,
            column=self.column,
            segment=self.segment,
            external_ref=self.external_ref,
            unit=self.unit,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rule_set_bundle(code: str, title: str) -> RuleSetBundle:
    """Starts a rule set bundle in status idle."""
    return RuleSetBundle(
        code=code,
        title=title,
        column="",
        segment="",
        external_ref="",
        unit="",
        amount=0.0,
        status=RuleSetBundleStatus.IDLE,
    )


class RuleSetBundleRule(Protocol):
    """A rule a rule set bundle must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetBundle) -> list[str]: ...


@dataclass
class RuleSetBundleAmountRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetBundle) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetBundleRequiredCodeRule:
    message: str

    def check(self, item: RuleSetBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetBundleCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetBundleSegmentLengthRule:
    max_length: int

    def check(self, item: RuleSetBundle) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetBundleRequiredTitleRule:
    message: str

    def check(self, item: RuleSetBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetBundleValidator:
    """Runs every rule of a rule set bundle."""

    rules: list[RuleSetBundleRule]

    def validate(self, item: RuleSetBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_bundle_validator() -> RuleSetBundleValidator:
    return RuleSetBundleValidator(
        rules=[RuleSetBundleAmountRangeRule(min=4.3, max=2326.4), RuleSetBundleRequiredCodeRule(message="rule set bundle needs a value"), RuleSetBundleCodeLengthRule(max_length=16), RuleSetBundleSegmentLengthRule(max_length=16), RuleSetBundleRequiredTitleRule(message="rule set bundle needs this field")],
    )


@dataclass
class RuleSetBundleView:
    """How screens and exports show a rule set bundle."""

    code: str
    title: str
    column: str
    segment: str
    external_ref_text: str
    unit_text: str
    amount_text: str
    status_label: str


def to_rule_set_bundle_view(item: RuleSetBundle) -> RuleSetBundleView:
    return RuleSetBundleView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 64),
        column=item.column,
        segment=truncate(item.segment, 64),
        external_ref_text=item.external_ref,
        unit_text=truncate(item.unit, 64),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_bundle_views(items: list[RuleSetBundle]) -> list[RuleSetBundleView]:
    views: list[RuleSetBundleView] = []
    for item in items:
        views.append(to_rule_set_bundle_view(item))
    return views


def sum_rule_set_bundle_view(view: RuleSetBundleView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


def rule_set_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46927.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46927.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rule_set_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
