"""Rolling evaluation policies: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_tier.legacy_evaluation_ledger import (
    classify_legacy_evaluation_ledger,
)
from acme_data.domains.mlops.evaluation.evaluation_tier.manual_evaluation_tier import ManualEvaluationTier
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingEvaluationPolicyStatus(StrEnum):
    """Where a rolling evaluation policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingEvaluationPolicy:
    """The record of a rolling evaluation policy and its current status."""

    code: str
    title: str
    retries: int
    attempts: int
    country: str
    maximum: float
    region: str
    minimum: float
    status: RollingEvaluationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingEvaluationPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingEvaluationPolicyStatus) -> bool:
        match self.status:
            case RollingEvaluationPolicyStatus.NEW:
                match next_:
                    case RollingEvaluationPolicyStatus.RUNNING | RollingEvaluationPolicyStatus.DONE:
                        return True
                return False
            case RollingEvaluationPolicyStatus.QUEUED:
                match next_:
                    case RollingEvaluationPolicyStatus.RUNNING | RollingEvaluationPolicyStatus.FAILED:
                        return True
                return False
            case RollingEvaluationPolicyStatus.RUNNING:
                return next_ == RollingEvaluationPolicyStatus.DONE or next_ == RollingEvaluationPolicyStatus.FAILED
            case RollingEvaluationPolicyStatus.DONE:
                match next_:
                    case RollingEvaluationPolicyStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingEvaluationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling evaluation policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_value(self) -> float:
        return round(float(self.retries) * self.maximum, 2)

    def copy(self) -> RollingEvaluationPolicy:
        return RollingEvaluationPolicy(
            code=self.code,
            title=self.title,
            retries=self.retries,
            attempts=self.attempts,
            country=self.country,
            maximum=self.maximum,
            region=self.region,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_evaluation_policy(code: str, title: str) -> RollingEvaluationPolicy:
    """Starts a rolling evaluation policy in status new."""
    return RollingEvaluationPolicy(
        code=code,
        title=title,
        retries=0,
        attempts=0,
        country="",
        maximum=0.0,
        region="",
        minimum=0.0,
        status=RollingEvaluationPolicyStatus.NEW,
    )


class RollingEvaluationPolicyRule(Protocol):
    """A rule a rolling evaluation policy must pass. Check returns its problems, or none."""

    def check(self, item: RollingEvaluationPolicy) -> list[str]: ...


@dataclass
class RollingEvaluationPolicyTitleLengthRule:
    max_length: int

    def check(self, item: RollingEvaluationPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingEvaluationPolicyRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RollingEvaluationPolicy) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingEvaluationPolicyRequiredRegionRule:
    message: str

    def check(self, item: RollingEvaluationPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingEvaluationPolicyAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollingEvaluationPolicy) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RollingEvaluationPolicyValidator:
    """Runs every rule of a rolling evaluation policy."""

    rules: list[RollingEvaluationPolicyRule]

    def validate(self, item: RollingEvaluationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingEvaluationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingEvaluationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_evaluation_policy_validator() -> RollingEvaluationPolicyValidator:
    return RollingEvaluationPolicyValidator(
        rules=[RollingEvaluationPolicyTitleLengthRule(max_length=1000), RollingEvaluationPolicyRetriesRangeRule(min=32, max=86400), RollingEvaluationPolicyRequiredRegionRule(message="rolling evaluation policy needs this field"), RollingEvaluationPolicyAttemptsRangeRule(min=1000, max=3600)],
    )


class RollingEvaluationPolicyStep(Protocol):
    """One step of the rolling evaluation policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingEvaluationPolicy, value: float) -> float: ...


@dataclass
class MinimumRollingEvaluationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingEvaluationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingEvaluationPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingEvaluationPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingEvaluationPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingEvaluationPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryRollingEvaluationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RollingEvaluationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingEvaluationPolicyEngine:
    """Runs the rolling evaluation policy steps in order and keeps a trace of each."""

    steps: list[RollingEvaluationPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingEvaluationPolicy) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[RollingEvaluationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_evaluation_policy_engine(flags: Registry) -> RollingEvaluationPolicyEngine:
    return RollingEvaluationPolicyEngine(
        steps=[MinimumRollingEvaluationPolicyAdjuster(minimum=42.6), FlaggedRollingEvaluationPolicyAdjuster(flags=flags, flag="rolling-evaluation-policy-weighted", percent=3.4), RoundingRollingEvaluationPolicyAdjuster(step=0.05), CountryRollingEvaluationPolicyAdjuster(factors={"south": 0.9, "central": 0.76})],
        trace=[],
        floor=0.5,
        ceiling=30509.7,
    )


@dataclass
class RollingEvaluationPolicyView:
    """How screens and exports show a rolling evaluation policy."""

    code: str
    title_text: str
    retries: str
    attempts: str
    country: str
    maximum_text: str
    region: str
    minimum: str
    status_label: str


def to_rolling_evaluation_policy_view(item: RollingEvaluationPolicy) -> RollingEvaluationPolicyView:
    return RollingEvaluationPolicyView(
        code=item.code,
        title_text=item.title,
        retries=str(item.retries),
        attempts=str(item.attempts),
        country=item.country,
        maximum_text=format(item.maximum, ".2f"),
        region=item.region,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_evaluation_policy_views(items: list[RollingEvaluationPolicy]) -> list[RollingEvaluationPolicyView]:
    views: list[RollingEvaluationPolicyView] = []
    for item in items:
        views.append(to_rolling_evaluation_policy_view(item))
    return views


def sum_rolling_evaluation_policy_view(view: RollingEvaluationPolicyView) -> float:
    parsed_retries = int(view.retries)
    parsed_attempts = int(view.attempts)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_retries) + float(parsed_attempts) + parsed_maximum


def merge_rolling_evaluation_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_evaluation_policy_code(code: str) -> str:
    """Puts a rolling evaluation policy code in its canonical REP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REP-"):
        return clean
    return f"REP-{clean.replace(' ', '-')}"


def summarize_manual_evaluation_tiers_for_policy(items: list[ManualEvaluationTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_evaluation_policies_from_tier(
    items: list[ManualEvaluationTier],
) -> list[RollingEvaluationPolicy]:
    out: list[RollingEvaluationPolicy] = []
    for item in items:
        derived = new_rolling_evaluation_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_rolling_evaluation_policy(item: RollingEvaluationPolicy) -> str:
    return classify_legacy_evaluation_ledger(item.net_value())
