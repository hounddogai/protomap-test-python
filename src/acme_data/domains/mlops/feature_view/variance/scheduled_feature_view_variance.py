"""Scheduled feature view variances: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledFeatureViewVarianceStatus(StrEnum):
    """Where a scheduled feature view variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledFeatureViewVariance:
    """A scheduled feature view variance. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    capacity: int
    timezone: str
    label: str
    status: ScheduledFeatureViewVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledFeatureViewVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledFeatureViewVarianceStatus) -> bool:
        match self.status:
            case ScheduledFeatureViewVarianceStatus.REQUESTED:
                match next_:
                    case ScheduledFeatureViewVarianceStatus.GRANTED:
                        return True
                return False
            case ScheduledFeatureViewVarianceStatus.GRANTED:
                return next_ == ScheduledFeatureViewVarianceStatus.REVOKED or next_ == ScheduledFeatureViewVarianceStatus.EXPIRED
            case ScheduledFeatureViewVarianceStatus.REVOKED:
                match next_:
                    case ScheduledFeatureViewVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledFeatureViewVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled feature view variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_load(self) -> float:
        return round(float(self.capacity) - self.amount, 2)

    def copy(self) -> ScheduledFeatureViewVariance:
        return ScheduledFeatureViewVariance(
            code=self.code,
            title=self.title,
            amount=self.amount,
            capacity=self.capacity,
            timezone=self.timezone,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_feature_view_variance(code: str, title: str) -> ScheduledFeatureViewVariance:
    """Starts a scheduled feature view variance in status requested."""
    return ScheduledFeatureViewVariance(
        code=code,
        title=title,
        amount=0.0,
        capacity=0,
        timezone="",
        label="",
        status=ScheduledFeatureViewVarianceStatus.REQUESTED,
    )


class ScheduledFeatureViewVarianceRule(Protocol):
    """A rule a scheduled feature view variance must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledFeatureViewVariance) -> list[str]: ...


@dataclass
class ScheduledFeatureViewVarianceCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledFeatureViewVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledFeatureViewVarianceTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledFeatureViewVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledFeatureViewVarianceAmountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledFeatureViewVariance) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledFeatureViewVarianceValidator:
    """Runs every rule of a scheduled feature view variance."""

    rules: list[ScheduledFeatureViewVarianceRule]

    def validate(self, item: ScheduledFeatureViewVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledFeatureViewVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledFeatureViewVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_feature_view_variance_validator() -> ScheduledFeatureViewVarianceValidator:
    return ScheduledFeatureViewVarianceValidator(
        rules=[ScheduledFeatureViewVarianceCodeLengthRule(max_length=64), ScheduledFeatureViewVarianceTitleLengthRule(max_length=16), ScheduledFeatureViewVarianceAmountRangeRule(min=7.0, max=3552.8)],
    )


class ScheduledFeatureViewVarianceStep(Protocol):
    """One step of the scheduled feature view variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledFeatureViewVariance, value: float) -> float: ...


@dataclass
class FlaggedScheduledFeatureViewVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledFeatureViewVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledFeatureViewVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledFeatureViewVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledFeatureViewVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledFeatureViewVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledFeatureViewVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledFeatureViewVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledFeatureViewVarianceCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ScheduledFeatureViewVariance, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class ScheduledFeatureViewVarianceEngine:
    """Runs the scheduled feature view variance steps in order and keeps a trace of each."""

    steps: list[ScheduledFeatureViewVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledFeatureViewVariance) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledFeatureViewVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_feature_view_variance_engine(flags: Registry) -> ScheduledFeatureViewVarianceEngine:
    return ScheduledFeatureViewVarianceEngine(
        steps=[FlaggedScheduledFeatureViewVarianceAdjuster(flags=flags, flag="scheduled-feature-view-variance-fallback", percent=7.9), RoundingScheduledFeatureViewVarianceAdjuster(step=0.25), TieredScheduledFeatureViewVarianceAdjuster(bounds=[1876.0, 4584.0], rates=[0.82, 1.16]), PercentScheduledFeatureViewVarianceAdjuster(percent=-5.3), ScheduledFeatureViewVarianceCapacityOffsetAdjuster(weight=0.21)],
        trace=[],
        floor=0.4,
        ceiling=67795.4,
    )


@dataclass
class ScheduledFeatureViewVarianceView:
    """How screens and exports show a scheduled feature view variance."""

    code: str
    title: str
    amount: str
    capacity: str
    timezone_text: str
    label: str
    status_label: str


def to_scheduled_feature_view_variance_view(item: ScheduledFeatureViewVariance) -> ScheduledFeatureViewVarianceView:
    return ScheduledFeatureViewVarianceView(
        code=item.code,
        title=item.title,
        amount=format(item.amount, ".2f"),
        capacity=str(item.capacity),
        timezone_text=item.timezone,
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_feature_view_variance_views(
    items: list[ScheduledFeatureViewVariance],
) -> list[ScheduledFeatureViewVarianceView]:
    views: list[ScheduledFeatureViewVarianceView] = []
    for item in items:
        views.append(to_scheduled_feature_view_variance_view(item))
    return views


def sum_scheduled_feature_view_variance_view(view: ScheduledFeatureViewVarianceView) -> float:
    parsed_amount = float(view.amount)
    parsed_capacity = int(view.capacity)
    return parsed_amount + float(parsed_capacity)


def scheduled_feature_view_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41624.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41624.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_feature_view_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-feature-view-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_feature_view_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
