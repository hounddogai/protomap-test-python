"""Rule set profiles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RuleSetProfileStatus(StrEnum):
    """Where a rule set profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RuleSetProfile:
    """A rule set profile. Its code is unique within a tenant."""

    code: str
    title: str
    version: int
    active: bool
    threshold: float
    description: str
    label: str
    feature_name: str
    rate: float
    null_ratio: float
    status: RuleSetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RuleSetProfileStatus) -> bool:
        match self.status:
            case RuleSetProfileStatus.NEW:
                match next_:
                    case RuleSetProfileStatus.RUNNING:
                        return True
                return False
            case RuleSetProfileStatus.QUEUED:
                return next_ == RuleSetProfileStatus.FAILED
            case RuleSetProfileStatus.RUNNING:
                match next_:
                    case RuleSetProfileStatus.FAILED:
                        return True
                return False
            case RuleSetProfileStatus.DONE:
                return next_ == RuleSetProfileStatus.FAILED
        return False

    def move_to(self, next_: RuleSetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'rule set profile'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.rate + self.null_ratio, 2)

    def copy(self) -> RuleSetProfile:
        return RuleSetProfile(
            code=self.code,
            title=self.title,
            version=self.version,
            active=self.active,
            threshold=self.threshold,
            description=self.description,
            label=self.label,
            feature_name=self.feature_name,
            rate=self.rate,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rule_set_profile(code: str, title: str) -> RuleSetProfile:
    """Starts a rule set profile in status new."""
    return RuleSetProfile(
        code=code,
        title=title,
        version=0,
        active=False,
        threshold=0.0,
        description="",
        label="",
        feature_name="",
        rate=0.0,
        null_ratio=0.0,
        status=RuleSetProfileStatus.NEW,
    )


class RuleSetProfileRule(Protocol):
    """A rule a rule set profile must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetProfile) -> list[str]: ...


@dataclass
class RuleSetProfileRequiredLabelRule:
    message: str

    def check(self, item: RuleSetProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetProfileTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetProfileRequiredCodeRule:
    message: str

    def check(self, item: RuleSetProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetProfileValidator:
    """Runs every rule of a rule set profile."""

    rules: list[RuleSetProfileRule]

    def validate(self, item: RuleSetProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_profile_validator() -> RuleSetProfileValidator:
    return RuleSetProfileValidator(
        rules=[RuleSetProfileRequiredLabelRule(message="rule set profile needs an entry"), RuleSetProfileTitleLengthRule(max_length=32), RuleSetProfileRequiredCodeRule(message="rule set profile needs this field")],
    )


class RuleSetProfileStep(Protocol):
    """One step of the rule set profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetProfile, value: float) -> float: ...


@dataclass
class RoundingRuleSetProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRuleSetProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetProfileRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: RuleSetProfile, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RuleSetProfileEngine:
    """Runs the rule set profile steps in order and keeps a trace of each."""

    steps: list[RuleSetProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetProfile) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_profile_engine() -> RuleSetProfileEngine:
    return RuleSetProfileEngine(
        steps=[RoundingRuleSetProfileAdjuster(step=0.05), MinimumRuleSetProfileAdjuster(minimum=21.6), RuleSetProfileRateOffsetAdjuster(weight=0.7)],
        trace=[],
        floor=2.5,
        ceiling=65349.7,
    )


@dataclass
class RuleSetProfileView:
    """How screens and exports show a rule set profile."""

    code: str
    title_text: str
    version: str
    active: str
    threshold: str
    description: str
    label: str
    feature_name: str
    rate: str
    null_ratio: str
    status_label: str


def to_rule_set_profile_view(item: RuleSetProfile) -> RuleSetProfileView:
    return RuleSetProfileView(
        code=truncate(item.code, 120),
        title_text=item.title,
        version=str(item.version),
        active=f"{item.active}",
        threshold=format(item.threshold, ".2f"),
        description=item.description,
        label=truncate(item.label, 64),
        feature_name=truncate(item.feature_name, 80),
        rate=format(item.rate, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_profile_views(items: list[RuleSetProfile]) -> list[RuleSetProfileView]:
    views: list[RuleSetProfileView] = []
    for item in items:
        views.append(to_rule_set_profile_view(item))
    return views


def sum_rule_set_profile_view(view: RuleSetProfileView) -> float:
    parsed_version = int(view.version)
    parsed_threshold = float(view.threshold)
    parsed_rate = float(view.rate)
    return float(parsed_version) + parsed_threshold + parsed_rate


def rule_set_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rule_set_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43082.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43082.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rule_set_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
