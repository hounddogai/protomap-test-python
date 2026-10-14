"""Export rules: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class ExportRuleStatus(StrEnum):
    """Where a export rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExportRule:
    """A export rule as the export team keeps it."""

    code: str
    name: str
    sample_rate: float
    timezone: str
    active: bool
    weight: float
    status: ExportRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExportRuleStatus) -> bool:
        match self.status:
            case ExportRuleStatus.OPEN:
                match next_:
                    case ExportRuleStatus.IN_REVIEW:
                        return True
                return False
            case ExportRuleStatus.IN_REVIEW:
                return next_ == ExportRuleStatus.ARCHIVED
            case ExportRuleStatus.RESOLVED:
                match next_:
                    case ExportRuleStatus.ARCHIVED:
                        return True
                return False
            case ExportRuleStatus.REOPENED:
                match next_:
                    case ExportRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export rule'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.weight + self.sample_rate, 2)

    def copy(self) -> ExportRule:
        return ExportRule(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            active=self.active,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_rule(code: str, name: str) -> ExportRule:
    """Starts a export rule in status open."""
    return ExportRule(
        code=code,
        name=name,
        sample_rate=0.0,
        timezone="",
        active=False,
        weight=0.0,
        status=ExportRuleStatus.OPEN,
    )


class ExportRuleRule(Protocol):
    """A rule a export rule must pass. Check returns its problems, or none."""

    def check(self, item: ExportRule) -> list[str]: ...


@dataclass
class ExportRuleAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ExportRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is inconsistent"]
        return []


@dataclass
class ExportRuleCodePrefixRule:
    prefix: str

    def check(self, item: ExportRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportRuleWeightRangeRule:
    min: float
    max: float

    def check(self, item: ExportRule) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ExportRuleRequiredTimezoneRule:
    message: str

    def check(self, item: ExportRule) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportRuleRequiredCodeRule:
    message: str

    def check(self, item: ExportRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportRuleValidator:
    """Runs every rule of a export rule."""

    rules: list[ExportRuleRule]

    def validate(self, item: ExportRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_rule_validator() -> ExportRuleValidator:
    return ExportRuleValidator(
        rules=[ExportRuleAllowedTimezoneRule(allowed=["strict"]), ExportRuleCodePrefixRule(prefix="Q"), ExportRuleWeightRangeRule(min=7.3, max=518.9), ExportRuleRequiredTimezoneRule(message="export rule needs a value"), ExportRuleRequiredCodeRule(message="export rule needs a value")],
    )


class ExportRuleFactor(Protocol):
    """One step of the export rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportRule, value: float) -> float: ...


@dataclass
class NameExportRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExportRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExportRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExportRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExportRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExportRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportRuleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ExportRule, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ExportRuleEngine:
    """Runs the export rule steps in order and keeps a trace of each."""

    steps: list[ExportRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportRule) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ExportRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_rule_engine() -> ExportRuleEngine:
    return ExportRuleEngine(
        steps=[NameExportRuleAdjuster(factors={"central": 0.92}), PercentExportRuleAdjuster(percent=-15.9), TieredExportRuleAdjuster(bounds=[3721.0, 4417.0, 5517.0, 9412.0], rates=[1.11, 1.1, 0.83, 1.11]), MinimumExportRuleAdjuster(minimum=10.1), CapExportRuleAdjuster(cap=6472.0), ExportRuleWeightOffsetAdjuster(weight=0.54)],
        trace=[],
        floor=2.3,
        ceiling=86887.9,
    )


@dataclass
class ExportRuleView:
    """How screens and exports show a export rule."""

    code: str
    name_text: str
    sample_rate: str
    timezone: str
    active: str
    weight: str
    status_label: str


def to_export_rule_view(item: ExportRule) -> ExportRuleView:
    return ExportRuleView(
        code=item.code,
        name_text=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        timezone=item.timezone,
        active=f"{item.active}",
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_rule_views(items: list[ExportRule]) -> list[ExportRuleView]:
    views: list[ExportRuleView] = []
    for item in items:
        views.append(to_export_rule_view(item))
    return views


def sum_export_rule_view(view: ExportRuleView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_weight = float(view.weight)
    return parsed_sample_rate + parsed_weight


def export_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_export_rule_code(code: str) -> str:
    """Puts a export rule code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"


def merge_export_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
