"""Experiment exceptions: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentExceptionStatus(StrEnum):
    """Where a experiment exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentException:
    """A experiment exception. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    ends_at: int
    accuracy: float
    feature_name: str
    reviewer: str
    country: str
    cost: float
    locale: str
    currency: str
    status: ExperimentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentExceptionStatus) -> bool:
        match self.status:
            case ExperimentExceptionStatus.NEW:
                return next_ == ExperimentExceptionStatus.DONE or next_ == ExperimentExceptionStatus.FAILED
            case ExperimentExceptionStatus.QUEUED:
                return next_ == ExperimentExceptionStatus.FAILED
            case ExperimentExceptionStatus.RUNNING:
                match next_:
                    case ExperimentExceptionStatus.FAILED:
                        return True
                return False
            case ExperimentExceptionStatus.DONE:
                return next_ == ExperimentExceptionStatus.FAILED
        return False

    def move_to(self, next_: ExperimentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.cost * float(self.ends_at), 2)

    def copy(self) -> ExperimentException:
        return ExperimentException(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            ends_at=self.ends_at,
            accuracy=self.accuracy,
            feature_name=self.feature_name,
            reviewer=self.reviewer,
            country=self.country,
            cost=self.cost,
            locale=self.locale,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_experiment_exception(code: str, title: str) -> ExperimentException:
    """Starts a experiment exception in status new."""
    return ExperimentException(
        code=code,
        title=title,
        ratio=0.0,
        ends_at=0,
        accuracy=0.0,
        feature_name="",
        reviewer="",
        country="",
        cost=0.0,
        locale="",
        currency="",
        status=ExperimentExceptionStatus.NEW,
    )


class ExperimentExceptionRule(Protocol):
    """A rule a experiment exception must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentException) -> list[str]: ...


@dataclass
class ExperimentExceptionAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentException) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentExceptionRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentException) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentExceptionAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: ExperimentException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is not allowed"]
        return []


@dataclass
class ExperimentExceptionReviewerLengthRule:
    max_length: int

    def check(self, item: ExperimentException) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentExceptionValidator:
    """Runs every rule of a experiment exception."""

    rules: list[ExperimentExceptionRule]

    def validate(self, item: ExperimentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_exception_validator() -> ExperimentExceptionValidator:
    return ExperimentExceptionValidator(
        rules=[ExperimentExceptionAccuracyRangeRule(min=4.6, max=2580.2), ExperimentExceptionRatioRangeRule(min=0.1, max=2399.1), ExperimentExceptionAllowedLocaleRule(allowed=["seasonal", "pending", "weighted"]), ExperimentExceptionReviewerLengthRule(max_length=255)],
    )


class ExperimentExceptionModifier(Protocol):
    """One step of the experiment exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentException, value: float) -> float: ...


@dataclass
class TieredExperimentExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExperimentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExperimentExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryExperimentExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ExperimentException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExperimentExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentExceptionEngine:
    """Runs the experiment exception steps in order and keeps a trace of each."""

    steps: list[ExperimentExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentException) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ExperimentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_exception_engine(flags: Registry) -> ExperimentExceptionEngine:
    return ExperimentExceptionEngine(
        steps=[TieredExperimentExceptionAdjuster(bounds=[343.0, 585.0, 6250.0, 8976.0], rates=[0.97, 0.99, 0.98, 0.99]), FlaggedExperimentExceptionAdjuster(flags=flags, flag="experiment-exception-strict", percent=-9.0), CapExperimentExceptionAdjuster(cap=48913.0), CountryExperimentExceptionAdjuster(factors={"retail": 1.38, "south": 1.36, "north": 0.8}), PercentExperimentExceptionAdjuster(percent=2.9)],
        trace=[],
        floor=3.0,
        ceiling=12347.3,
    )


@dataclass
class ExperimentExceptionView:
    """How screens and exports show a experiment exception."""

    code: str
    title: str
    ratio: str
    ends_at: str
    accuracy: str
    feature_name: str
    reviewer: str
    country_text: str
    cost: str
    locale: str
    currency: str
    status_label: str


def to_experiment_exception_view(item: ExperimentException) -> ExperimentExceptionView:
    return ExperimentExceptionView(
        code=item.code,
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        ends_at=str(item.ends_at),
        accuracy=format(item.accuracy, ".2f"),
        feature_name=truncate(item.feature_name, 80),
        reviewer=item.reviewer,
        country_text=item.country,
        cost=format(item.cost, ".2f"),
        locale=truncate(item.locale, 64),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_exception_views(items: list[ExperimentException]) -> list[ExperimentExceptionView]:
    views: list[ExperimentExceptionView] = []
    for item in items:
        views.append(to_experiment_exception_view(item))
    return views


def sum_experiment_exception_view(view: ExperimentExceptionView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_ends_at = int(view.ends_at)
    parsed_accuracy = float(view.accuracy)
    return parsed_ratio + float(parsed_ends_at) + parsed_accuracy


@dataclass
class ExperimentExceptionReport:
    """Totals of experiment exceptions by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_experiment_exception_report(
    title: str,
    items: list[ExperimentException],
    clock: Clock,
) -> ExperimentExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def experiment_exception_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_experiment_exception_code(code: str) -> str:
    """Puts a experiment exception code in its canonical EE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EE-"):
        return clean
    return f"EE-{clean.replace(' ', '-')}"


def classify_experiment_exception(score: float) -> str:
    """Names the band a experiment exception score falls in."""
    if score < 25.3:
        return "elevated"
    if score < 26.3:
        return "high"
    if score < 50.7:
        return "ok"
    if score < 85.5:
        return "critical"
    return "minimal"
