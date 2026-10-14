"""Cursor rules: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CursorRuleStatus(StrEnum):
    """Where a cursor rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CursorRule:
    """A cursor rule. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    archived: bool
    currency: str
    locale: str
    summary: str
    checksum: str
    score: float
    status: CursorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CursorRuleStatus) -> bool:
        match self.status:
            case CursorRuleStatus.REQUESTED:
                match next_:
                    case CursorRuleStatus.GRANTED | CursorRuleStatus.EXPIRED:
                        return True
                return False
            case CursorRuleStatus.GRANTED:
                return next_ == CursorRuleStatus.REVOKED
            case CursorRuleStatus.REVOKED:
                match next_:
                    case CursorRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'cursor rule'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> CursorRule:
        return CursorRule(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            archived=self.archived,
            currency=self.currency,
            locale=self.locale,
            summary=self.summary,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cursor_rule(code: str, label: str) -> CursorRule:
    """Starts a cursor rule in status requested."""
    return CursorRule(
        code=code,
        label=label,
        owner_id="",
        archived=False,
        currency="",
        locale="",
        summary="",
        checksum="",
        score=0.0,
        status=CursorRuleStatus.REQUESTED,
    )


class CursorRuleRule(Protocol):
    """A rule a cursor rule must pass. Check returns its problems, or none."""

    def check(self, item: CursorRule) -> list[str]: ...


@dataclass
class CursorRuleLabelLengthRule:
    max_length: int

    def check(self, item: CursorRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorRuleCurrencyLengthRule:
    max_length: int

    def check(self, item: CursorRule) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorRuleOwnerIdLengthRule:
    max_length: int

    def check(self, item: CursorRule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorRuleAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: CursorRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is not allowed"]
        return []


@dataclass
class CursorRuleRequiredLabelRule:
    message: str

    def check(self, item: CursorRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorRuleRequiredCurrencyRule:
    message: str

    def check(self, item: CursorRule) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorRuleValidator:
    """Runs every rule of a cursor rule."""

    rules: list[CursorRuleRule]

    def validate(self, item: CursorRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_rule_validator() -> CursorRuleValidator:
    return CursorRuleValidator(
        rules=[CursorRuleLabelLengthRule(max_length=3600), CursorRuleCurrencyLengthRule(max_length=255), CursorRuleOwnerIdLengthRule(max_length=86400), CursorRuleAllowedLocaleRule(allowed=["default", "seasonal"]), CursorRuleRequiredLabelRule(message="cursor rule needs a value"), CursorRuleRequiredCurrencyRule(message="cursor rule needs a value")],
    )


class CursorRuleStep(Protocol):
    """One step of the cursor rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorRule, value: float) -> float: ...


@dataclass
class LocaleCursorRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CursorRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCursorRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCursorRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCursorRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorRuleScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: CursorRule, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingCursorRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CursorRuleEngine:
    """Runs the cursor rule steps in order and keeps a trace of each."""

    steps: list[CursorRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorRule) -> float:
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

    def evaluate_all(self, items: list[CursorRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_rule_engine(flags: Registry) -> CursorRuleEngine:
    return CursorRuleEngine(
        steps=[LocaleCursorRuleAdjuster(factors={"central": 1.3, "north": 0.75}), MinimumCursorRuleAdjuster(minimum=41.5), TieredCursorRuleAdjuster(bounds=[1180.0, 1846.0], rates=[1.14, 1.13]), FlaggedCursorRuleAdjuster(flags=flags, flag="cursor-rule-tiered", percent=-6.2), CursorRuleScoreOffsetAdjuster(weight=1.86), RoundingCursorRuleAdjuster(step=0.25)],
        trace=[],
        floor=4.3,
        ceiling=86513.5,
    )


def merge_cursor_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cursor_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83502.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83502.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cursor_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_cursor_rule(score: float) -> str:
    """Names the band a cursor rule score falls in."""
    if score < 13.0:
        return "critical"
    if score < 18.6:
        return "ok"
    if score < 45.3:
        return "high"
    if score < 86.5:
        return "watch"
    return "low"
