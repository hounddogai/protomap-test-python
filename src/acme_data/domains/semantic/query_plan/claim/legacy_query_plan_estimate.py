"""Legacy query plan estimates: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.review.join_path_review import classify_join_path_review
from acme_data.domains.semantic.join_path.review.join_path_template import JoinPathTemplate
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyQueryPlanEstimateStatus(StrEnum):
    """Where a legacy query plan estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyQueryPlanEstimate:
    """One legacy query plan estimate, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    label: str
    timezone: str
    status: LegacyQueryPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryPlanEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryPlanEstimateStatus) -> bool:
        match self.status:
            case LegacyQueryPlanEstimateStatus.NEW:
                match next_:
                    case LegacyQueryPlanEstimateStatus.QUEUED | LegacyQueryPlanEstimateStatus.FAILED:
                        return True
                return False
            case LegacyQueryPlanEstimateStatus.QUEUED:
                match next_:
                    case LegacyQueryPlanEstimateStatus.FAILED:
                        return True
                return False
            case LegacyQueryPlanEstimateStatus.RUNNING:
                match next_:
                    case LegacyQueryPlanEstimateStatus.DONE | LegacyQueryPlanEstimateStatus.FAILED:
                        return True
                return False
            case LegacyQueryPlanEstimateStatus.DONE:
                return next_ == LegacyQueryPlanEstimateStatus.FAILED
        return False

    def move_to(self, next_: LegacyQueryPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy query plan estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> LegacyQueryPlanEstimate:
        return LegacyQueryPlanEstimate(
            code=self.code,
            title=self.title,
            retries=self.retries,
            label=self.label,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_query_plan_estimate(code: str, title: str) -> LegacyQueryPlanEstimate:
    """Starts a legacy query plan estimate in status new."""
    return LegacyQueryPlanEstimate(
        code=code,
        title=title,
        retries=0,
        label="",
        timezone="",
        status=LegacyQueryPlanEstimateStatus.NEW,
    )


class LegacyQueryPlanEstimateRule(Protocol):
    """A rule a legacy query plan estimate must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryPlanEstimate) -> list[str]: ...


@dataclass
class LegacyQueryPlanEstimateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQueryPlanEstimate) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyQueryPlanEstimateRequiredTimezoneRule:
    message: str

    def check(self, item: LegacyQueryPlanEstimate) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryPlanEstimateTitleLengthRule:
    max_length: int

    def check(self, item: LegacyQueryPlanEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryPlanEstimateValidator:
    """Runs every rule of a legacy query plan estimate."""

    rules: list[LegacyQueryPlanEstimateRule]

    def validate(self, item: LegacyQueryPlanEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQueryPlanEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryPlanEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_plan_estimate_validator() -> LegacyQueryPlanEstimateValidator:
    return LegacyQueryPlanEstimateValidator(
        rules=[LegacyQueryPlanEstimateRetriesRangeRule(min=16, max=3600), LegacyQueryPlanEstimateRequiredTimezoneRule(message="legacy query plan estimate needs a value"), LegacyQueryPlanEstimateTitleLengthRule(max_length=64)],
    )


class LegacyQueryPlanEstimateStep(Protocol):
    """One step of the legacy query plan estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQueryPlanEstimate, value: float) -> float: ...


@dataclass
class CapLegacyQueryPlanEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyQueryPlanEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyQueryPlanEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyQueryPlanEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLegacyQueryPlanEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyQueryPlanEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleLegacyQueryPlanEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyQueryPlanEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyQueryPlanEstimateRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LegacyQueryPlanEstimate, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class LegacyQueryPlanEstimateEngine:
    """Runs the legacy query plan estimate steps in order and keeps a trace of each."""

    steps: list[LegacyQueryPlanEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyQueryPlanEstimate) -> float:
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

    def evaluate_all(self, items: list[LegacyQueryPlanEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_query_plan_estimate_engine() -> LegacyQueryPlanEstimateEngine:
    return LegacyQueryPlanEstimateEngine(
        steps=[CapLegacyQueryPlanEstimateAdjuster(cap=10031.0), TieredLegacyQueryPlanEstimateAdjuster(bounds=[6410.0, 9173.0, 9511.0], rates=[1.01, 1.18, 1.2]), PercentLegacyQueryPlanEstimateAdjuster(percent=16.6), TitleLegacyQueryPlanEstimateAdjuster(factors={"retail": 1.23}), LegacyQueryPlanEstimateRetriesOffsetAdjuster(weight=1.39)],
        trace=[],
        floor=1.7,
        ceiling=68095.4,
    )


@dataclass
class LegacyQueryPlanEstimateView:
    """How screens and exports show a legacy query plan estimate."""

    code_text: str
    title: str
    retries_text: str
    label: str
    timezone_text: str
    status_label: str


def to_legacy_query_plan_estimate_view(item: LegacyQueryPlanEstimate) -> LegacyQueryPlanEstimateView:
    return LegacyQueryPlanEstimateView(
        code_text=item.code,
        title=item.title,
        retries_text=str(item.retries),
        label=item.label,
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_plan_estimate_views(items: list[LegacyQueryPlanEstimate]) -> list[LegacyQueryPlanEstimateView]:
    views: list[LegacyQueryPlanEstimateView] = []
    for item in items:
        views.append(to_legacy_query_plan_estimate_view(item))
    return views


def sum_legacy_query_plan_estimate_view(view: LegacyQueryPlanEstimateView) -> float:
    parsed_retries = int(view.retries_text)
    return float(parsed_retries)


def legacy_query_plan_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57295.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57295.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_query_plan_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-query-plan-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_join_path_templates_for_estimate(items: list[JoinPathTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_query_plan_estimates_from_template(
    items: list[JoinPathTemplate],
) -> list[LegacyQueryPlanEstimate]:
    out: list[LegacyQueryPlanEstimate] = []
    for item in items:
        derived = new_legacy_query_plan_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_legacy_query_plan_estimate(item: LegacyQueryPlanEstimate) -> str:
    return classify_join_path_review(item.measured_value())
