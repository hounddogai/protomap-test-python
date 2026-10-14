"""Primary sync run rules: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimarySyncRunRuleStatus(StrEnum):
    """Where a primary sync run rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimarySyncRunRule:
    """A primary sync run rule. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    quantity: int
    score: float
    maximum: float
    owner_id: str
    status: PrimarySyncRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySyncRunRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimarySyncRunRuleStatus) -> bool:
        match self.status:
            case PrimarySyncRunRuleStatus.OPEN:
                match next_:
                    case PrimarySyncRunRuleStatus.ARCHIVED:
                        return True
                return False
            case PrimarySyncRunRuleStatus.IN_REVIEW:
                match next_:
                    case PrimarySyncRunRuleStatus.RESOLVED:
                        return True
                return False
            case PrimarySyncRunRuleStatus.RESOLVED:
                match next_:
                    case PrimarySyncRunRuleStatus.ARCHIVED:
                        return True
                return False
            case PrimarySyncRunRuleStatus.REOPENED:
                match next_:
                    case PrimarySyncRunRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySyncRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary sync run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(self.score * float(self.quantity), 2)

    def copy(self) -> PrimarySyncRunRule:
        return PrimarySyncRunRule(
            code=self.code,
            name=self.name,
            locale=self.locale,
            quantity=self.quantity,
            score=self.score,
            maximum=self.maximum,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_sync_run_rule(code: str, name: str) -> PrimarySyncRunRule:
    """Starts a primary sync run rule in status open."""
    return PrimarySyncRunRule(
        code=code,
        name=name,
        locale="",
        quantity=0,
        score=0.0,
        maximum=0.0,
        owner_id="",
        status=PrimarySyncRunRuleStatus.OPEN,
    )


class PrimarySyncRunRuleRule(Protocol):
    """A rule a primary sync run rule must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySyncRunRule) -> list[str]: ...


@dataclass
class PrimarySyncRunRuleRequiredOwnerIdRule:
    message: str

    def check(self, item: PrimarySyncRunRule) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySyncRunRuleRequiredLocaleRule:
    message: str

    def check(self, item: PrimarySyncRunRule) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySyncRunRuleLocaleLengthRule:
    max_length: int

    def check(self, item: PrimarySyncRunRule) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySyncRunRuleRequiredCodeRule:
    message: str

    def check(self, item: PrimarySyncRunRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySyncRunRuleScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimarySyncRunRule) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class PrimarySyncRunRuleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimarySyncRunRule) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySyncRunRuleValidator:
    """Runs every rule of a primary sync run rule."""

    rules: list[PrimarySyncRunRuleRule]

    def validate(self, item: PrimarySyncRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySyncRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySyncRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_sync_run_rule_validator() -> PrimarySyncRunRuleValidator:
    return PrimarySyncRunRuleValidator(
        rules=[PrimarySyncRunRuleRequiredOwnerIdRule(message="primary sync run rule needs a value"), PrimarySyncRunRuleRequiredLocaleRule(message="primary sync run rule needs a value"), PrimarySyncRunRuleLocaleLengthRule(max_length=120), PrimarySyncRunRuleRequiredCodeRule(message="primary sync run rule needs this field"), PrimarySyncRunRuleScoreRangeRule(min=7.8, max=3181.1), PrimarySyncRunRuleMaximumRangeRule(min=2.4, max=422.5)],
    )


class PrimarySyncRunRuleStep(Protocol):
    """One step of the primary sync run rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySyncRunRule, value: float) -> float: ...


@dataclass
class CapPrimarySyncRunRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimarySyncRunRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocalePrimarySyncRunRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PrimarySyncRunRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimarySyncRunRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySyncRunRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimarySyncRunRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimarySyncRunRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimarySyncRunRuleEngine:
    """Runs the primary sync run rule steps in order and keeps a trace of each."""

    steps: list[PrimarySyncRunRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimarySyncRunRule) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimarySyncRunRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_sync_run_rule_engine() -> PrimarySyncRunRuleEngine:
    return PrimarySyncRunRuleEngine(
        steps=[CapPrimarySyncRunRuleAdjuster(cap=6476.0), LocalePrimarySyncRunRuleAdjuster(factors={"central": 1.19, "retail": 0.99}), MinimumPrimarySyncRunRuleAdjuster(minimum=49.3), RoundingPrimarySyncRunRuleAdjuster(step=0.1)],
        trace=[],
        floor=4.3,
        ceiling=27441.7,
    )


def probe_primary_sync_run_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-sync-run-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_sync_run_rule_code(code: str) -> str:
    """Puts a primary sync run rule code in its canonical PSRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSRR-"):
        return clean
    return f"PSRR-{clean.replace(' ', '-')}"


def merge_primary_sync_run_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
