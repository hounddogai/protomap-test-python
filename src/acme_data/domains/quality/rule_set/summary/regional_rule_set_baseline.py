"""Regional rule set baselines: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalRuleSetBaselineStatus(StrEnum):
    """Where a regional rule set baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalRuleSetBaseline:
    """One regional rule set baseline, with what the planners need to act on it."""

    code: str
    title: str
    margin: float
    approved: bool
    attributes: dict[str, str]
    revision: int
    threshold: float
    status: RegionalRuleSetBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRuleSetBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalRuleSetBaselineStatus) -> bool:
        match self.status:
            case RegionalRuleSetBaselineStatus.PLANNED:
                match next_:
                    case RegionalRuleSetBaselineStatus.IN_PROGRESS | RegionalRuleSetBaselineStatus.COMPLETED:
                        return True
                return False
            case RegionalRuleSetBaselineStatus.SCHEDULED:
                return next_ == RegionalRuleSetBaselineStatus.COMPLETED
            case RegionalRuleSetBaselineStatus.IN_PROGRESS:
                return next_ == RegionalRuleSetBaselineStatus.COMPLETED
            case RegionalRuleSetBaselineStatus.COMPLETED:
                match next_:
                    case RegionalRuleSetBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRuleSetBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rule set baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.revision) + self.margin, 2)

    def copy(self) -> RegionalRuleSetBaseline:
        return RegionalRuleSetBaseline(
            code=self.code,
            title=self.title,
            margin=self.margin,
            approved=self.approved,
            attributes=self.attributes,
            revision=self.revision,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_rule_set_baseline(code: str, title: str) -> RegionalRuleSetBaseline:
    """Starts a regional rule set baseline in status planned."""
    return RegionalRuleSetBaseline(
        code=code,
        title=title,
        margin=0.0,
        approved=False,
        attributes={},
        revision=0,
        threshold=0.0,
        status=RegionalRuleSetBaselineStatus.PLANNED,
    )


class RegionalRuleSetBaselineRule(Protocol):
    """A rule a regional rule set baseline must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRuleSetBaseline) -> list[str]: ...


@dataclass
class RegionalRuleSetBaselineCodeLengthRule:
    max_length: int

    def check(self, item: RegionalRuleSetBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRuleSetBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RegionalRuleSetBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class RegionalRuleSetBaselineRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalRuleSetBaseline) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalRuleSetBaselineValidator:
    """Runs every rule of a regional rule set baseline."""

    rules: list[RegionalRuleSetBaselineRule]

    def validate(self, item: RegionalRuleSetBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRuleSetBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRuleSetBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rule_set_baseline_validator() -> RegionalRuleSetBaselineValidator:
    return RegionalRuleSetBaselineValidator(
        rules=[RegionalRuleSetBaselineCodeLengthRule(max_length=1000), RegionalRuleSetBaselineAllowedTitleRule(allowed=["weighted", "manual", "global"]), RegionalRuleSetBaselineRevisionRangeRule(min=120, max=86400)],
    )


class RegionalRuleSetBaselineStep(Protocol):
    """One step of the regional rule set baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRuleSetBaseline, value: float) -> float: ...


@dataclass
class MinimumRegionalRuleSetBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalRuleSetBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalRuleSetBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalRuleSetBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalRuleSetBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalRuleSetBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalRuleSetBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalRuleSetBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalRuleSetBaselineEngine:
    """Runs the regional rule set baseline steps in order and keeps a trace of each."""

    steps: list[RegionalRuleSetBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalRuleSetBaseline) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalRuleSetBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_rule_set_baseline_engine() -> RegionalRuleSetBaselineEngine:
    return RegionalRuleSetBaselineEngine(
        steps=[MinimumRegionalRuleSetBaselineAdjuster(minimum=47.2), CapRegionalRuleSetBaselineAdjuster(cap=33297.0), TieredRegionalRuleSetBaselineAdjuster(bounds=[5047.0, 5763.0, 7465.0], rates=[0.92, 0.99, 0.96]), RoundingRegionalRuleSetBaselineAdjuster(step=0.1)],
        trace=[],
        floor=2.0,
        ceiling=95061.6,
    )


@dataclass
class RegionalRuleSetBaselineView:
    """How screens and exports show a regional rule set baseline."""

    code: str
    title: str
    margin: str
    approved: str
    revision_text: str
    threshold: str
    status_label: str


def to_regional_rule_set_baseline_view(item: RegionalRuleSetBaseline) -> RegionalRuleSetBaselineView:
    return RegionalRuleSetBaselineView(
        code=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        approved=f"{item.approved}",
        revision_text=str(item.revision),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_rule_set_baseline_views(items: list[RegionalRuleSetBaseline]) -> list[RegionalRuleSetBaselineView]:
    views: list[RegionalRuleSetBaselineView] = []
    for item in items:
        views.append(to_regional_rule_set_baseline_view(item))
    return views


def sum_regional_rule_set_baseline_view(view: RegionalRuleSetBaselineView) -> float:
    parsed_margin = float(view.margin)
    parsed_revision = int(view.revision_text)
    parsed_threshold = float(view.threshold)
    return parsed_margin + float(parsed_revision) + parsed_threshold


def regional_rule_set_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_rule_set_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def regional_rule_set_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3622.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3622.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_rule_set_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
