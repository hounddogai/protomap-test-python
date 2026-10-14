"""Analysis notices: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AnalysisNoticeStatus(StrEnum):
    """Where a analysis notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AnalysisNotice:
    """A analysis notice as the analysis team keeps it."""

    code: str
    title: str
    version: int
    batch_size: int
    label: str
    discount: float
    grace_days: int
    status: AnalysisNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AnalysisNoticeStatus) -> bool:
        match self.status:
            case AnalysisNoticeStatus.IDLE:
                return next_ == AnalysisNoticeStatus.DRAINING
            case AnalysisNoticeStatus.WARMING:
                return next_ == AnalysisNoticeStatus.READY or next_ == AnalysisNoticeStatus.DRAINING
            case AnalysisNoticeStatus.READY:
                return next_ == AnalysisNoticeStatus.DRAINING or next_ == AnalysisNoticeStatus.STOPPED
            case AnalysisNoticeStatus.DRAINING:
                return next_ == AnalysisNoticeStatus.STOPPED
        return False

    def move_to(self, next_: AnalysisNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'analysis notice'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.batch_size) - float(self.grace_days), 2)

    def copy(self) -> AnalysisNotice:
        return AnalysisNotice(
            code=self.code,
            title=self.title,
            version=self.version,
            batch_size=self.batch_size,
            label=self.label,
            discount=self.discount,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_analysis_notice(code: str, title: str) -> AnalysisNotice:
    """Starts a analysis notice in status idle."""
    return AnalysisNotice(
        code=code,
        title=title,
        version=0,
        batch_size=0,
        label="",
        discount=0.0,
        grace_days=0,
        status=AnalysisNoticeStatus.IDLE,
    )


class AnalysisNoticeRule(Protocol):
    """A rule a analysis notice must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisNotice) -> list[str]: ...


@dataclass
class AnalysisNoticeGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisNotice) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisNoticeVersionRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisNotice) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class AnalysisNoticeRequiredTitleRule:
    message: str

    def check(self, item: AnalysisNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisNoticeValidator:
    """Runs every rule of a analysis notice."""

    rules: list[AnalysisNoticeRule]

    def validate(self, item: AnalysisNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_notice_validator() -> AnalysisNoticeValidator:
    return AnalysisNoticeValidator(
        rules=[AnalysisNoticeGraceDaysRangeRule(min=64, max=255), AnalysisNoticeVersionRangeRule(min=3600, max=3600), AnalysisNoticeRequiredTitleRule(message="analysis notice needs an entry")],
    )


class AnalysisNoticeModifier(Protocol):
    """One step of the analysis notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisNotice, value: float) -> float: ...


@dataclass
class MinimumAnalysisNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAnalysisNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAnalysisNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAnalysisNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleAnalysisNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AnalysisNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AnalysisNoticeEngine:
    """Runs the analysis notice steps in order and keeps a trace of each."""

    steps: list[AnalysisNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisNotice) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_notice_engine() -> AnalysisNoticeEngine:
    return AnalysisNoticeEngine(
        steps=[MinimumAnalysisNoticeAdjuster(minimum=1.4), CapAnalysisNoticeAdjuster(cap=29700.0), TieredAnalysisNoticeAdjuster(bounds=[332.0, 7357.0, 7801.0], rates=[1.07, 0.97, 0.93]), PercentAnalysisNoticeAdjuster(percent=11.5), TitleAnalysisNoticeAdjuster(factors={"retail": 1.38, "west": 0.72, "east": 1.08})],
        trace=[],
        floor=3.9,
        ceiling=3285.1,
    )


@dataclass
class AnalysisNoticeView:
    """How screens and exports show a analysis notice."""

    code: str
    title: str
    version_text: str
    batch_size_text: str
    label: str
    discount: str
    grace_days: str
    status_label: str


def to_analysis_notice_view(item: AnalysisNotice) -> AnalysisNoticeView:
    return AnalysisNoticeView(
        code=item.code,
        title=truncate(item.title, 40),
        version_text=str(item.version),
        batch_size_text=str(item.batch_size),
        label=truncate(item.label, 40),
        discount=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_notice_views(items: list[AnalysisNotice]) -> list[AnalysisNoticeView]:
    views: list[AnalysisNoticeView] = []
    for item in items:
        views.append(to_analysis_notice_view(item))
    return views


def sum_analysis_notice_view(view: AnalysisNoticeView) -> float:
    parsed_version = int(view.version_text)
    parsed_batch_size = int(view.batch_size_text)
    parsed_discount = float(view.discount)
    return float(parsed_version) + float(parsed_batch_size) + parsed_discount


def analysis_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_analysis_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def analysis_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def analysis_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94598.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94598.0:
            break
        spent += amount
        accepted += 1
    return accepted
