"""Legacy consent rules: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class LegacyConsentRuleStatus(StrEnum):
    """Where a legacy consent rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyConsentRule:
    """A legacy consent rule. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    active: bool
    approved: bool
    ceiling: float
    priority: int
    rate: float
    status: LegacyConsentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsentRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsentRuleStatus) -> bool:
        match self.status:
            case LegacyConsentRuleStatus.OPEN:
                return next_ == LegacyConsentRuleStatus.IN_REVIEW or next_ == LegacyConsentRuleStatus.REOPENED
            case LegacyConsentRuleStatus.IN_REVIEW:
                return next_ == LegacyConsentRuleStatus.REOPENED or next_ == LegacyConsentRuleStatus.ARCHIVED
            case LegacyConsentRuleStatus.RESOLVED:
                return next_ == LegacyConsentRuleStatus.REOPENED or next_ == LegacyConsentRuleStatus.ARCHIVED
            case LegacyConsentRuleStatus.REOPENED:
                match next_:
                    case LegacyConsentRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consent rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy consent rule'} {self.code}"

    def projected_load(self) -> float:
        return round(self.weight + self.ceiling, 2)

    def copy(self) -> LegacyConsentRule:
        return LegacyConsentRule(
            code=self.code,
            name=self.name,
            weight=self.weight,
            active=self.active,
            approved=self.approved,
            ceiling=self.ceiling,
            priority=self.priority,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_consent_rule(code: str, name: str) -> LegacyConsentRule:
    """Starts a legacy consent rule in status open."""
    return LegacyConsentRule(
        code=code,
        name=name,
        weight=0.0,
        active=False,
        approved=False,
        ceiling=0.0,
        priority=0,
        rate=0.0,
        status=LegacyConsentRuleStatus.OPEN,
    )


class LegacyConsentRuleRule(Protocol):
    """A rule a legacy consent rule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsentRule) -> list[str]: ...


@dataclass
class LegacyConsentRulePriorityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyConsentRule) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConsentRuleActiveGuardRule:
    limit: float

    def check(self, item: LegacyConsentRule) -> list[str]:
        if item.active and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while active"]
        return []


@dataclass
class LegacyConsentRuleCodePrefixRule:
    prefix: str

    def check(self, item: LegacyConsentRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyConsentRuleRequiredCodeRule:
    message: str

    def check(self, item: LegacyConsentRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentRuleValidator:
    """Runs every rule of a legacy consent rule."""

    rules: list[LegacyConsentRuleRule]

    def validate(self, item: LegacyConsentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyConsentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consent_rule_validator() -> LegacyConsentRuleValidator:
    return LegacyConsentRuleValidator(
        rules=[LegacyConsentRulePriorityRangeRule(min=64, max=255), LegacyConsentRuleActiveGuardRule(limit=1.6), LegacyConsentRuleCodePrefixRule(prefix="X"), LegacyConsentRuleRequiredCodeRule(message="legacy consent rule needs an entry")],
    )


class LegacyConsentRuleStep(Protocol):
    """One step of the legacy consent rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConsentRule, value: float) -> float: ...


@dataclass
class NameLegacyConsentRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyConsentRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyConsentRuleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: LegacyConsentRule, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class MinimumLegacyConsentRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyConsentRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyConsentRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyConsentRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyConsentRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyConsentRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyConsentRuleEngine:
    """Runs the legacy consent rule steps in order and keeps a trace of each."""

    steps: list[LegacyConsentRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyConsentRule) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyConsentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_consent_rule_engine(flags: Registry) -> LegacyConsentRuleEngine:
    return LegacyConsentRuleEngine(
        steps=[NameLegacyConsentRuleAdjuster(factors={"west": 1.25, "south": 0.86}), LegacyConsentRuleWeightOffsetAdjuster(weight=1.96), MinimumLegacyConsentRuleAdjuster(minimum=20.9), PercentLegacyConsentRuleAdjuster(percent=-14.6), FlaggedLegacyConsentRuleAdjuster(flags=flags, flag="legacy-consent-rule-weighted", percent=-7.8)],
        trace=[],
        floor=0.3,
        ceiling=4039.5,
    )


@dataclass
class LegacyConsentRuleView:
    """How screens and exports show a legacy consent rule."""

    code: str
    name_text: str
    weight: str
    active: str
    approved: str
    ceiling: str
    priority: str
    rate_text: str
    status_label: str


def to_legacy_consent_rule_view(item: LegacyConsentRule) -> LegacyConsentRuleView:
    return LegacyConsentRuleView(
        code=item.code,
        name_text=truncate(item.name, 80),
        weight=format(item.weight, ".2f"),
        active=f"{item.active}",
        approved=f"{item.approved}",
        ceiling=format(item.ceiling, ".2f"),
        priority=str(item.priority),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_consent_rule_views(items: list[LegacyConsentRule]) -> list[LegacyConsentRuleView]:
    views: list[LegacyConsentRuleView] = []
    for item in items:
        views.append(to_legacy_consent_rule_view(item))
    return views


def sum_legacy_consent_rule_view(view: LegacyConsentRuleView) -> float:
    parsed_weight = float(view.weight)
    parsed_ceiling = float(view.ceiling)
    parsed_priority = int(view.priority)
    return parsed_weight + parsed_ceiling + float(parsed_priority)


def classify_legacy_consent_rule(score: float) -> str:
    """Names the band a legacy consent rule score falls in."""
    if score < 15.6:
        return "watch"
    if score < 38.3:
        return "elevated"
    return "ok"


def merge_legacy_consent_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_consent_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_consent_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
