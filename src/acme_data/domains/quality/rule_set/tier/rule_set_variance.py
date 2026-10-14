"""Rule set variances: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RuleSetVarianceStatus(StrEnum):
    """Where a rule set variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RuleSetVariance:
    """A rule set variance as the rule set team keeps it."""

    code: str
    label: str
    tags: list[str]
    weight: float
    drift: float
    expires_at: int
    ceiling: float
    status: RuleSetVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RuleSetVarianceStatus) -> bool:
        match self.status:
            case RuleSetVarianceStatus.PLANNED:
                return next_ == RuleSetVarianceStatus.SCHEDULED or next_ == RuleSetVarianceStatus.COMPLETED
            case RuleSetVarianceStatus.SCHEDULED:
                return next_ == RuleSetVarianceStatus.IN_PROGRESS or next_ == RuleSetVarianceStatus.CANCELLED
            case RuleSetVarianceStatus.IN_PROGRESS:
                match next_:
                    case RuleSetVarianceStatus.COMPLETED | RuleSetVarianceStatus.CANCELLED:
                        return True
                return False
            case RuleSetVarianceStatus.COMPLETED:
                match next_:
                    case RuleSetVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rule set variance'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.drift * float(self.expires_at), 2)

    def copy(self) -> RuleSetVariance:
        return RuleSetVariance(
            code=self.code,
            label=self.label,
            tags=self.tags,
            weight=self.weight,
            drift=self.drift,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_variance(code: str, label: str) -> RuleSetVariance:
    """Starts a rule set variance in status planned."""
    return RuleSetVariance(
        code=code,
        label=label,
        tags=[],
        weight=0.0,
        drift=0.0,
        expires_at=0,
        ceiling=0.0,
        status=RuleSetVarianceStatus.PLANNED,
    )


class RuleSetVarianceRule(Protocol):
    """A rule a rule set variance must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetVariance) -> list[str]: ...


@dataclass
class RuleSetVarianceAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RuleSetVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class RuleSetVarianceCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetVarianceCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetVariance) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class RuleSetVarianceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RuleSetVariance) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RuleSetVarianceCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetVarianceValidator:
    """Runs every rule of a rule set variance."""

    rules: list[RuleSetVarianceRule]

    def validate(self, item: RuleSetVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_variance_validator() -> RuleSetVarianceValidator:
    return RuleSetVarianceValidator(
        rules=[RuleSetVarianceAllowedLabelRule(allowed=["rolling", "seasonal", "weighted"]), RuleSetVarianceCodeLengthRule(max_length=86400), RuleSetVarianceCeilingRangeRule(min=8.0, max=2049.5), RuleSetVarianceTagsLimitRule(max_count=120, banned=["lenient"]), RuleSetVarianceCodePrefixRule(prefix="REF")],
    )


class RuleSetVarianceModifier(Protocol):
    """One step of the rule set variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetVariance, value: float) -> float: ...


@dataclass
class MinimumRuleSetVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRuleSetVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRuleSetVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRuleSetVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRuleSetVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RuleSetVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetVarianceEngine:
    """Runs the rule set variance steps in order and keeps a trace of each."""

    steps: list[RuleSetVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetVariance) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_variance_engine() -> RuleSetVarianceEngine:
    return RuleSetVarianceEngine(
        steps=[MinimumRuleSetVarianceAdjuster(minimum=39.5), CapRuleSetVarianceAdjuster(cap=38607.0), TieredRuleSetVarianceAdjuster(bounds=[399.0, 5950.0, 7946.0, 8561.0], rates=[1.16, 1.13, 0.97, 1.13]), PercentRuleSetVarianceAdjuster(percent=20.1), LabelRuleSetVarianceAdjuster(factors={"south": 0.83})],
        trace=[],
        floor=3.0,
        ceiling=94704.1,
    )


@dataclass
class RuleSetVarianceView:
    """How screens and exports show a rule set variance."""

    code: str
    label: str
    weight: str
    drift: str
    expires_at: str
    ceiling: str
    status_label: str


def to_rule_set_variance_view(item: RuleSetVariance) -> RuleSetVarianceView:
    return RuleSetVarianceView(
        code=item.code,
        label=truncate(item.label, 120),
        weight=format(item.weight, ".2f"),
        drift=format(item.drift, ".2f"),
        expires_at=str(item.expires_at),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_variance_views(items: list[RuleSetVariance]) -> list[RuleSetVarianceView]:
    views: list[RuleSetVarianceView] = []
    for item in items:
        views.append(to_rule_set_variance_view(item))
    return views


def sum_rule_set_variance_view(view: RuleSetVarianceView) -> float:
    parsed_weight = float(view.weight)
    parsed_drift = float(view.drift)
    parsed_expires_at = int(view.expires_at)
    return parsed_weight + parsed_drift + float(parsed_expires_at)


def rule_set_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59870.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59870.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rule_set_variance(score: float) -> str:
    """Names the band a rule set variance score falls in."""
    if score < 7.2:
        return "critical"
    if score < 11.9:
        return "elevated"
    if score < 60.4:
        return "watch"
    if score < 62.3:
        return "low"
    return "minimal"


def merge_rule_set_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rule_set_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
