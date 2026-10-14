"""Schedule rules: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.entry.schedule_policy import SchedulePolicy, classify_schedule_policy
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduleRuleStatus(StrEnum):
    """Where a schedule rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduleRule:
    """One schedule rule, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    minimum: float
    attributes: dict[str, str]
    status: ScheduleRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduleRuleStatus) -> bool:
        match self.status:
            case ScheduleRuleStatus.IDLE:
                match next_:
                    case ScheduleRuleStatus.DRAINING:
                        return True
                return False
            case ScheduleRuleStatus.WARMING:
                return next_ == ScheduleRuleStatus.READY or next_ == ScheduleRuleStatus.DRAINING
            case ScheduleRuleStatus.READY:
                return next_ == ScheduleRuleStatus.DRAINING or next_ == ScheduleRuleStatus.STOPPED
            case ScheduleRuleStatus.DRAINING:
                return next_ == ScheduleRuleStatus.STOPPED
        return False

    def move_to(self, next_: ScheduleRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schedule rule'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> ScheduleRule:
        return ScheduleRule(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            minimum=self.minimum,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_rule(code: str, label: str) -> ScheduleRule:
    """Starts a schedule rule in status idle."""
    return ScheduleRule(
        code=code,
        label=label,
        owner_id="",
        minimum=0.0,
        attributes={},
        status=ScheduleRuleStatus.IDLE,
    )


class ScheduleRuleRule(Protocol):
    """A rule a schedule rule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleRule) -> list[str]: ...


@dataclass
class ScheduleRuleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleRuleOwnerIdLengthRule:
    max_length: int

    def check(self, item: ScheduleRule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleRuleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleRule) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ScheduleRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduleRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ScheduleRuleRequiredLabelRule:
    message: str

    def check(self, item: ScheduleRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleRuleValidator:
    """Runs every rule of a schedule rule."""

    rules: list[ScheduleRuleRule]

    def validate(self, item: ScheduleRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_rule_validator() -> ScheduleRuleValidator:
    return ScheduleRuleValidator(
        rules=[ScheduleRuleCodePrefixRule(prefix="OPS"), ScheduleRuleOwnerIdLengthRule(max_length=86400), ScheduleRuleMinimumRangeRule(min=4.7, max=4645.6), ScheduleRuleAllowedCodeRule(allowed=["strict", "batched", "regional"]), ScheduleRuleRequiredLabelRule(message="schedule rule needs an entry")],
    )


class ScheduleRuleAdjuster(Protocol):
    """One step of the schedule rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleRule, value: float) -> float: ...


@dataclass
class LabelScheduleRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduleRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduleRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduleRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduleRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduleRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleRuleEngine:
    """Runs the schedule rule steps in order and keeps a trace of each."""

    steps: list[ScheduleRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduleRule) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduleRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schedule_rule_engine() -> ScheduleRuleEngine:
    return ScheduleRuleEngine(
        steps=[LabelScheduleRuleAdjuster(factors={"west": 1.37, "retail": 1.05, "south": 0.92}), TieredScheduleRuleAdjuster(bounds=[5303.0, 5670.0, 9222.0], rates=[0.84, 0.84, 1.15]), PercentScheduleRuleAdjuster(percent=23.0), MinimumScheduleRuleAdjuster(minimum=7.3), CapScheduleRuleAdjuster(cap=8504.0)],
        trace=[],
        floor=1.9,
        ceiling=6083.4,
    )


def schedule_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_schedule_rule(score: float) -> str:
    """Names the band a schedule rule score falls in."""
    if score < 68.4:
        return "minimal"
    if score < 94.3:
        return "medium"
    return "high"


def schedule_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79394.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79394.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_schedule_policies_for_rule(items: list[SchedulePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_schedule_rules_from_policy(items: list[SchedulePolicy]) -> list[ScheduleRule]:
    out: list[ScheduleRule] = []
    for item in items:
        derived = new_schedule_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_schedule_rule(item: ScheduleRule) -> str:
    return classify_schedule_policy(item.measured_value())
