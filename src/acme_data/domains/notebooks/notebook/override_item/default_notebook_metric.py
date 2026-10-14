"""Default notebook metrics: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultNotebookMetricStatus(StrEnum):
    """Where a default notebook metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultNotebookMetric:
    """A default notebook metric as the notebook team keeps it."""

    code: str
    name: str
    ratio: float
    weight: float
    label: str
    discount: float
    row_count: int
    currency: str
    expires_at: int
    maximum: float
    status: DefaultNotebookMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookMetricStatus) -> bool:
        match self.status:
            case DefaultNotebookMetricStatus.DRAFT:
                return next_ == DefaultNotebookMetricStatus.PENDING or next_ == DefaultNotebookMetricStatus.SUSPENDED
            case DefaultNotebookMetricStatus.PENDING:
                return next_ == DefaultNotebookMetricStatus.ACTIVE or next_ == DefaultNotebookMetricStatus.CLOSED
            case DefaultNotebookMetricStatus.ACTIVE:
                match next_:
                    case DefaultNotebookMetricStatus.SUSPENDED | DefaultNotebookMetricStatus.CLOSED:
                        return True
                return False
            case DefaultNotebookMetricStatus.SUSPENDED:
                return next_ == DefaultNotebookMetricStatus.CLOSED
        return False

    def move_to(self, next_: DefaultNotebookMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default notebook metric'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.maximum - self.ratio, 2)

    def copy(self) -> DefaultNotebookMetric:
        return DefaultNotebookMetric(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            weight=self.weight,
            label=self.label,
            discount=self.discount,
            row_count=self.row_count,
            currency=self.currency,
            expires_at=self.expires_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_notebook_metric(code: str, name: str) -> DefaultNotebookMetric:
    """Starts a default notebook metric in status draft."""
    return DefaultNotebookMetric(
        code=code,
        name=name,
        ratio=0.0,
        weight=0.0,
        label="",
        discount=0.0,
        row_count=0,
        currency="",
        expires_at=0,
        maximum=0.0,
        status=DefaultNotebookMetricStatus.DRAFT,
    )


class DefaultNotebookMetricRule(Protocol):
    """A rule a default notebook metric must pass. Check returns its problems, or none."""

    def check(self, item: DefaultNotebookMetric) -> list[str]: ...


@dataclass
class DefaultNotebookMetricCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookMetric) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookMetricNameLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookMetricRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultNotebookMetric) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultNotebookMetricValidator:
    """Runs every rule of a default notebook metric."""

    rules: list[DefaultNotebookMetricRule]

    def validate(self, item: DefaultNotebookMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultNotebookMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultNotebookMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_notebook_metric_validator() -> DefaultNotebookMetricValidator:
    return DefaultNotebookMetricValidator(
        rules=[DefaultNotebookMetricCurrencyLengthRule(max_length=120), DefaultNotebookMetricNameLengthRule(max_length=32), DefaultNotebookMetricRatioRangeRule(min=8.9, max=706.4)],
    )


class DefaultNotebookMetricAdjuster(Protocol):
    """One step of the default notebook metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultNotebookMetric, value: float) -> float: ...


@dataclass
class MinimumDefaultNotebookMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultNotebookMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultNotebookMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultNotebookMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultNotebookMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultNotebookMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultNotebookMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultNotebookMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDefaultNotebookMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultNotebookMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultNotebookMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultNotebookMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultNotebookMetricEngine:
    """Runs the default notebook metric steps in order and keeps a trace of each."""

    steps: list[DefaultNotebookMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultNotebookMetric) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[DefaultNotebookMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_notebook_metric_engine(flags: Registry) -> DefaultNotebookMetricEngine:
    return DefaultNotebookMetricEngine(
        steps=[MinimumDefaultNotebookMetricAdjuster(minimum=15.4), PercentDefaultNotebookMetricAdjuster(percent=-6.3), RoundingDefaultNotebookMetricAdjuster(step=0.25), FlaggedDefaultNotebookMetricAdjuster(flags=flags, flag="default-notebook-metric-pending", percent=3.3), NameDefaultNotebookMetricAdjuster(factors={"west": 0.8, "retail": 1.13, "north": 1.36}), TieredDefaultNotebookMetricAdjuster(bounds=[1362.0, 8192.0], rates=[0.93, 1.07])],
        trace=[],
        floor=1.1,
        ceiling=42268.7,
    )


@dataclass
class DefaultNotebookMetricView:
    """How screens and exports show a default notebook metric."""

    code: str
    name: str
    ratio: str
    weight_text: str
    label_text: str
    discount: str
    row_count: str
    currency_text: str
    expires_at_text: str
    maximum: str
    status_label: str


def to_default_notebook_metric_view(item: DefaultNotebookMetric) -> DefaultNotebookMetricView:
    return DefaultNotebookMetricView(
        code=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        weight_text=format(item.weight, ".2f"),
        label_text=truncate(item.label, 120),
        discount=format(item.discount, ".2f"),
        row_count=str(item.row_count),
        currency_text=item.currency,
        expires_at_text=str(item.expires_at),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_notebook_metric_views(items: list[DefaultNotebookMetric]) -> list[DefaultNotebookMetricView]:
    views: list[DefaultNotebookMetricView] = []
    for item in items:
        views.append(to_default_notebook_metric_view(item))
    return views


def sum_default_notebook_metric_view(view: DefaultNotebookMetricView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_weight = float(view.weight_text)
    parsed_discount = float(view.discount)
    return parsed_ratio + parsed_weight + parsed_discount


def default_notebook_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44320.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44320.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_notebook_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_notebook_metric(score: float) -> str:
    """Names the band a default notebook metric score falls in."""
    if score < 1.7:
        return "low"
    if score < 15.8:
        return "elevated"
    if score < 35.1:
        return "critical"
    if score < 44.9:
        return "medium"
    return "watch"


def probe_default_notebook_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-notebook-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
