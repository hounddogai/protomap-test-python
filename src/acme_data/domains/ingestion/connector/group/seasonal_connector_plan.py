"""Seasonal connector plans: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class SeasonalConnectorPlanStatus(StrEnum):
    """Where a seasonal connector plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalConnectorPlan:
    """The record of a seasonal connector plan and its current status."""

    code: str
    title: str
    attempts: int
    region: str
    reviewer: str
    category: str
    drift: float
    tags: list[str]
    quantity: int
    grace_days: int
    status: SeasonalConnectorPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConnectorPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConnectorPlanStatus) -> bool:
        match self.status:
            case SeasonalConnectorPlanStatus.OPEN:
                return next_ == SeasonalConnectorPlanStatus.REOPENED
            case SeasonalConnectorPlanStatus.IN_REVIEW:
                match next_:
                    case SeasonalConnectorPlanStatus.RESOLVED | SeasonalConnectorPlanStatus.ARCHIVED:
                        return True
                return False
            case SeasonalConnectorPlanStatus.RESOLVED:
                return next_ == SeasonalConnectorPlanStatus.REOPENED or next_ == SeasonalConnectorPlanStatus.ARCHIVED
            case SeasonalConnectorPlanStatus.REOPENED:
                match next_:
                    case SeasonalConnectorPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConnectorPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal connector plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal connector plan'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.quantity) + float(self.attempts), 2)

    def copy(self) -> SeasonalConnectorPlan:
        return SeasonalConnectorPlan(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            region=self.region,
            reviewer=self.reviewer,
            category=self.category,
            drift=self.drift,
            tags=self.tags,
            quantity=self.quantity,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_connector_plan(code: str, title: str) -> SeasonalConnectorPlan:
    """Starts a seasonal connector plan in status open."""
    return SeasonalConnectorPlan(
        code=code,
        title=title,
        attempts=0,
        region="",
        reviewer="",
        category="",
        drift=0.0,
        tags=[],
        quantity=0,
        grace_days=0,
        status=SeasonalConnectorPlanStatus.OPEN,
    )


class SeasonalConnectorPlanRule(Protocol):
    """A rule a seasonal connector plan must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConnectorPlan) -> list[str]: ...


@dataclass
class SeasonalConnectorPlanTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalConnectorPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConnectorPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConnectorPlan) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConnectorPlanDriftRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalConnectorPlan) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConnectorPlanRequiredReviewerRule:
    message: str

    def check(self, item: SeasonalConnectorPlan) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorPlanTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SeasonalConnectorPlan) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SeasonalConnectorPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConnectorPlan) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConnectorPlanValidator:
    """Runs every rule of a seasonal connector plan."""

    rules: list[SeasonalConnectorPlanRule]

    def validate(self, item: SeasonalConnectorPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalConnectorPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConnectorPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_connector_plan_validator() -> SeasonalConnectorPlanValidator:
    return SeasonalConnectorPlanValidator(
        rules=[SeasonalConnectorPlanTitleLengthRule(max_length=120), SeasonalConnectorPlanAttemptsRangeRule(min=16, max=120), SeasonalConnectorPlanDriftRangeRule(min=5.5, max=2084.3), SeasonalConnectorPlanRequiredReviewerRule(message="seasonal connector plan needs a value"), SeasonalConnectorPlanTagsLimitRule(max_count=16, banned=["regional", "strict"]), SeasonalConnectorPlanGraceDaysRangeRule(min=32, max=64)],
    )


class SeasonalConnectorPlanAdjuster(Protocol):
    """One step of the seasonal connector plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConnectorPlan, value: float) -> float: ...


@dataclass
class CapSeasonalConnectorPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalConnectorPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionSeasonalConnectorPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SeasonalConnectorPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalConnectorPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConnectorPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalConnectorPlanAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: SeasonalConnectorPlan, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class SeasonalConnectorPlanEngine:
    """Runs the seasonal connector plan steps in order and keeps a trace of each."""

    steps: list[SeasonalConnectorPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalConnectorPlan) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConnectorPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_connector_plan_engine() -> SeasonalConnectorPlanEngine:
    return SeasonalConnectorPlanEngine(
        steps=[CapSeasonalConnectorPlanAdjuster(cap=35443.0), RegionSeasonalConnectorPlanAdjuster(factors={"west": 1.08, "central": 1.35}), PercentSeasonalConnectorPlanAdjuster(percent=21.2), SeasonalConnectorPlanAttemptsOffsetAdjuster(weight=1.72)],
        trace=[],
        floor=4.2,
        ceiling=44112.4,
    )


def classify_seasonal_connector_plan(score: float) -> str:
    """Names the band a seasonal connector plan score falls in."""
    if score < 12.5:
        return "watch"
    if score < 73.8:
        return "ok"
    if score < 75.1:
        return "elevated"
    if score < 80.9:
        return "medium"
    return "high"


def seasonal_connector_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_seasonal_connector_plan_code(code: str) -> str:
    """Puts a seasonal connector plan code in its canonical SCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCP-"):
        return clean
    return f"SCP-{clean.replace(' ', '-')}"
