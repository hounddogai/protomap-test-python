"""Legacy access request policies: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class LegacyAccessRequestPolicyStatus(StrEnum):
    """Where a legacy access request policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyAccessRequestPolicy:
    """One legacy access request policy, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    discount: float
    label: str
    null_ratio: float
    ceiling: float
    status: LegacyAccessRequestPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAccessRequestPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyAccessRequestPolicyStatus) -> bool:
        match self.status:
            case LegacyAccessRequestPolicyStatus.REQUESTED:
                match next_:
                    case LegacyAccessRequestPolicyStatus.REVOKED | LegacyAccessRequestPolicyStatus.EXPIRED:
                        return True
                return False
            case LegacyAccessRequestPolicyStatus.GRANTED:
                match next_:
                    case LegacyAccessRequestPolicyStatus.REVOKED:
                        return True
                return False
            case LegacyAccessRequestPolicyStatus.REVOKED:
                match next_:
                    case LegacyAccessRequestPolicyStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAccessRequestPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy access request policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy access request policy'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.null_ratio + self.discount, 2)

    def copy(self) -> LegacyAccessRequestPolicy:
        return LegacyAccessRequestPolicy(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            discount=self.discount,
            label=self.label,
            null_ratio=self.null_ratio,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_access_request_policy(code: str, title: str) -> LegacyAccessRequestPolicy:
    """Starts a legacy access request policy in status requested."""
    return LegacyAccessRequestPolicy(
        code=code,
        title=title,
        floor_value=0.0,
        discount=0.0,
        label="",
        null_ratio=0.0,
        ceiling=0.0,
        status=LegacyAccessRequestPolicyStatus.REQUESTED,
    )


class LegacyAccessRequestPolicyRule(Protocol):
    """A rule a legacy access request policy must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAccessRequestPolicy) -> list[str]: ...


@dataclass
class LegacyAccessRequestPolicyRequiredLabelRule:
    message: str

    def check(self, item: LegacyAccessRequestPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestPolicyRequiredCodeRule:
    message: str

    def check(self, item: LegacyAccessRequestPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestPolicyNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyAccessRequestPolicy) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyAccessRequestPolicyDiscountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyAccessRequestPolicy) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class LegacyAccessRequestPolicyRequiredTitleRule:
    message: str

    def check(self, item: LegacyAccessRequestPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestPolicyValidator:
    """Runs every rule of a legacy access request policy."""

    rules: list[LegacyAccessRequestPolicyRule]

    def validate(self, item: LegacyAccessRequestPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyAccessRequestPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAccessRequestPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_access_request_policy_validator() -> LegacyAccessRequestPolicyValidator:
    return LegacyAccessRequestPolicyValidator(
        rules=[LegacyAccessRequestPolicyRequiredLabelRule(message="legacy access request policy needs this field"), LegacyAccessRequestPolicyRequiredCodeRule(message="legacy access request policy needs a value"), LegacyAccessRequestPolicyNullRatioRangeRule(min=7.0, max=3732.2), LegacyAccessRequestPolicyDiscountRangeRule(min=9.1, max=4769.7), LegacyAccessRequestPolicyRequiredTitleRule(message="legacy access request policy needs an entry")],
    )


class LegacyAccessRequestPolicyAdjuster(Protocol):
    """One step of the legacy access request policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAccessRequestPolicy, value: float) -> float: ...


@dataclass
class TieredLegacyAccessRequestPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyAccessRequestPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyAccessRequestPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyAccessRequestPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleLegacyAccessRequestPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyAccessRequestPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLegacyAccessRequestPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyAccessRequestPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyAccessRequestPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyAccessRequestPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyAccessRequestPolicyEngine:
    """Runs the legacy access request policy steps in order and keeps a trace of each."""

    steps: list[LegacyAccessRequestPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyAccessRequestPolicy) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LegacyAccessRequestPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_access_request_policy_engine(flags: Registry) -> LegacyAccessRequestPolicyEngine:
    return LegacyAccessRequestPolicyEngine(
        steps=[TieredLegacyAccessRequestPolicyAdjuster(bounds=[1099.0, 2270.0, 3303.0, 6894.0], rates=[0.94, 0.98, 1.01, 1.09]), MinimumLegacyAccessRequestPolicyAdjuster(minimum=12.7), TitleLegacyAccessRequestPolicyAdjuster(factors={"central": 1.14}), FlaggedLegacyAccessRequestPolicyAdjuster(flags=flags, flag="legacy-access-request-policy-weighted", percent=1.3), PercentLegacyAccessRequestPolicyAdjuster(percent=18.3)],
        trace=[],
        floor=3.8,
        ceiling=73661.0,
    )


def merge_legacy_access_request_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_access_request_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
