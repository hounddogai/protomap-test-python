"""Expectation agreements: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.rollup.strict_rule_set_rollup import (
    StrictRuleSetRollup,
    strict_rule_set_rollup_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExpectationAgreementStatus(StrEnum):
    """Where a expectation agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationAgreement:
    """The record of a expectation agreement and its current status."""

    code: str
    name: str
    budget: float
    timezone: str
    feature_name: str
    freshness_hours: int
    status: ExpectationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationAgreementStatus) -> bool:
        match self.status:
            case ExpectationAgreementStatus.PROPOSED:
                return next_ == ExpectationAgreementStatus.APPROVED
            case ExpectationAgreementStatus.APPROVED:
                return next_ == ExpectationAgreementStatus.REJECTED
            case ExpectationAgreementStatus.REJECTED:
                match next_:
                    case ExpectationAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation agreement'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.budget - float(self.freshness_hours), 2)

    def copy(self) -> ExpectationAgreement:
        return ExpectationAgreement(
            code=self.code,
            name=self.name,
            budget=self.budget,
            timezone=self.timezone,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_expectation_agreement(code: str, name: str) -> ExpectationAgreement:
    """Starts a expectation agreement in status proposed."""
    return ExpectationAgreement(
        code=code,
        name=name,
        budget=0.0,
        timezone="",
        feature_name="",
        freshness_hours=0,
        status=ExpectationAgreementStatus.PROPOSED,
    )


class ExpectationAgreementRule(Protocol):
    """A rule a expectation agreement must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationAgreement) -> list[str]: ...


@dataclass
class ExpectationAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationAgreementFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationAgreement) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ExpectationAgreementNameLengthRule:
    max_length: int

    def check(self, item: ExpectationAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationAgreementRequiredNameRule:
    message: str

    def check(self, item: ExpectationAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationAgreementTimezoneLengthRule:
    max_length: int

    def check(self, item: ExpectationAgreement) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationAgreementValidator:
    """Runs every rule of a expectation agreement."""

    rules: list[ExpectationAgreementRule]

    def validate(self, item: ExpectationAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_agreement_validator() -> ExpectationAgreementValidator:
    return ExpectationAgreementValidator(
        rules=[ExpectationAgreementCodeLengthRule(max_length=32), ExpectationAgreementFreshnessHoursRangeRule(min=16, max=32), ExpectationAgreementNameLengthRule(max_length=80), ExpectationAgreementRequiredNameRule(message="expectation agreement needs a value"), ExpectationAgreementTimezoneLengthRule(max_length=16)],
    )


class ExpectationAgreementModifier(Protocol):
    """One step of the expectation agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationAgreement, value: float) -> float: ...


@dataclass
class CapExpectationAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumExpectationAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExpectationAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationAgreementEngine:
    """Runs the expectation agreement steps in order and keeps a trace of each."""

    steps: list[ExpectationAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationAgreement) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ExpectationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_agreement_engine(flags: Registry) -> ExpectationAgreementEngine:
    return ExpectationAgreementEngine(
        steps=[CapExpectationAgreementAdjuster(cap=27142.0), MinimumExpectationAgreementAdjuster(minimum=2.4), FlaggedExpectationAgreementAdjuster(flags=flags, flag="expectation-agreement-fallback", percent=-9.7)],
        trace=[],
        floor=3.1,
        ceiling=7787.1,
    )


@dataclass
class ExpectationAgreementView:
    """How screens and exports show a expectation agreement."""

    code_text: str
    name: str
    budget: str
    timezone: str
    feature_name: str
    freshness_hours_text: str
    status_label: str


def to_expectation_agreement_view(item: ExpectationAgreement) -> ExpectationAgreementView:
    return ExpectationAgreementView(
        code_text=item.code,
        name=item.name,
        budget=format(item.budget, ".2f"),
        timezone=item.timezone,
        feature_name=item.feature_name,
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_agreement_views(items: list[ExpectationAgreement]) -> list[ExpectationAgreementView]:
    views: list[ExpectationAgreementView] = []
    for item in items:
        views.append(to_expectation_agreement_view(item))
    return views


def sum_expectation_agreement_view(view: ExpectationAgreementView) -> float:
    parsed_budget = float(view.budget)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_budget + float(parsed_freshness_hours)


def probe_expectation_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_expectation_agreement(score: float) -> str:
    """Names the band a expectation agreement score falls in."""
    if score < 27.7:
        return "minimal"
    if score < 29.3:
        return "watch"
    return "elevated"


def merge_expectation_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def expectation_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_strict_rule_set_rollups_for_agreement(items: list[StrictRuleSetRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_expectation_agreements_from_rollup(items: list[StrictRuleSetRollup]) -> list[ExpectationAgreement]:
    out: list[ExpectationAgreement] = []
    for item in items:
        derived = new_expectation_agreement(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_expectation_agreement(item: ExpectationAgreement) -> str:
    return strict_rule_set_rollup_bucket(item.weighted_load())
