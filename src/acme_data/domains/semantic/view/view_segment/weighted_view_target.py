"""Weighted view targets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class WeightedViewTargetStatus(StrEnum):
    """Where a weighted view target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedViewTarget:
    """A weighted view target as the view team keeps it."""

    code: str
    label: str
    contact_email: str
    tags: list[str]
    active: bool
    feature_name: str
    version: int
    freshness_hours: int
    status: WeightedViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewTargetStatus) -> bool:
        match self.status:
            case WeightedViewTargetStatus.OPEN:
                match next_:
                    case WeightedViewTargetStatus.IN_REVIEW | WeightedViewTargetStatus.RESOLVED:
                        return True
                return False
            case WeightedViewTargetStatus.IN_REVIEW:
                match next_:
                    case WeightedViewTargetStatus.RESOLVED | WeightedViewTargetStatus.REOPENED:
                        return True
                return False
            case WeightedViewTargetStatus.RESOLVED:
                return next_ == WeightedViewTargetStatus.REOPENED
            case WeightedViewTargetStatus.REOPENED:
                match next_:
                    case WeightedViewTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.version) - float(self.freshness_hours), 2)

    def copy(self) -> WeightedViewTarget:
        return WeightedViewTarget(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            tags=self.tags,
            active=self.active,
            feature_name=self.feature_name,
            version=self.version,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_view_target(code: str, label: str) -> WeightedViewTarget:
    """Starts a weighted view target in status open."""
    return WeightedViewTarget(
        code=code,
        label=label,
        contact_email="",
        tags=[],
        active=False,
        feature_name="",
        version=0,
        freshness_hours=0,
        status=WeightedViewTargetStatus.OPEN,
    )


class WeightedViewTargetRule(Protocol):
    """A rule a weighted view target must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewTarget) -> list[str]: ...


@dataclass
class WeightedViewTargetRequiredFeatureNameRule:
    message: str

    def check(self, item: WeightedViewTarget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewTargetRequiredContactEmailRule:
    message: str

    def check(self, item: WeightedViewTarget) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewTargetLabelLengthRule:
    max_length: int

    def check(self, item: WeightedViewTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewTargetValidator:
    """Runs every rule of a weighted view target."""

    rules: list[WeightedViewTargetRule]

    def validate(self, item: WeightedViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_target_validator() -> WeightedViewTargetValidator:
    return WeightedViewTargetValidator(
        rules=[WeightedViewTargetRequiredFeatureNameRule(message="weighted view target needs this field"), WeightedViewTargetRequiredContactEmailRule(message="weighted view target needs this field"), WeightedViewTargetLabelLengthRule(max_length=3600)],
    )


class WeightedViewTargetStep(Protocol):
    """One step of the weighted view target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewTarget, value: float) -> float: ...


@dataclass
class TieredWeightedViewTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedViewTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelWeightedViewTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedViewTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedViewTargetVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: WeightedViewTarget, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class PercentWeightedViewTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedViewTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedViewTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedViewTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedViewTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedViewTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedViewTargetEngine:
    """Runs the weighted view target steps in order and keeps a trace of each."""

    steps: list[WeightedViewTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedViewTarget) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[WeightedViewTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_view_target_engine(flags: Registry) -> WeightedViewTargetEngine:
    return WeightedViewTargetEngine(
        steps=[TieredWeightedViewTargetAdjuster(bounds=[4521.0, 8451.0], rates=[1.03, 1.14]), LabelWeightedViewTargetAdjuster(factors={"online": 1.23}), WeightedViewTargetVersionOffsetAdjuster(weight=0.54), PercentWeightedViewTargetAdjuster(percent=-23.9), FlaggedWeightedViewTargetAdjuster(flags=flags, flag="weighted-view-target-strict", percent=8.7), MinimumWeightedViewTargetAdjuster(minimum=10.4)],
        trace=[],
        floor=3.6,
        ceiling=23974.4,
    )


@dataclass
class WeightedViewTargetView:
    """How screens and exports show a weighted view target."""

    code: str
    label_text: str
    contact_email: str
    active: str
    feature_name: str
    version: str
    freshness_hours: str
    status_label: str


def to_weighted_view_target_view(item: WeightedViewTarget) -> WeightedViewTargetView:
    return WeightedViewTargetView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 64),
        contact_email=truncate(item.contact_email, 80),
        active=f"{item.active}",
        feature_name=truncate(item.feature_name, 80),
        version=str(item.version),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_view_target_views(items: list[WeightedViewTarget]) -> list[WeightedViewTargetView]:
    views: list[WeightedViewTargetView] = []
    for item in items:
        views.append(to_weighted_view_target_view(item))
    return views


def sum_weighted_view_target_view(view: WeightedViewTargetView) -> float:
    parsed_version = int(view.version)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_version) + float(parsed_freshness_hours)


def weighted_view_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def weighted_view_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_view_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def weighted_view_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43808.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43808.0:
            break
        spent += amount
        accepted += 1
    return accepted
