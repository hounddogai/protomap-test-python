"""Rolling exposure templates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingExposureTemplateStatus(StrEnum):
    """Where a rolling exposure template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingExposureTemplate:
    """The record of a rolling exposure template and its current status."""

    code: str
    title: str
    country: str
    visible: bool
    partition: str
    score: float
    status: RollingExposureTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExposureTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingExposureTemplateStatus) -> bool:
        match self.status:
            case RollingExposureTemplateStatus.DRAFT:
                match next_:
                    case RollingExposureTemplateStatus.ACTIVE:
                        return True
                return False
            case RollingExposureTemplateStatus.PENDING:
                match next_:
                    case RollingExposureTemplateStatus.ACTIVE:
                        return True
                return False
            case RollingExposureTemplateStatus.ACTIVE:
                match next_:
                    case RollingExposureTemplateStatus.CLOSED:
                        return True
                return False
            case RollingExposureTemplateStatus.SUSPENDED:
                return next_ == RollingExposureTemplateStatus.CLOSED
        return False

    def move_to(self, next_: RollingExposureTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling exposure template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling exposure template'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> RollingExposureTemplate:
        return RollingExposureTemplate(
            code=self.code,
            title=self.title,
            country=self.country,
            visible=self.visible,
            partition=self.partition,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_exposure_template(code: str, title: str) -> RollingExposureTemplate:
    """Starts a rolling exposure template in status draft."""
    return RollingExposureTemplate(
        code=code,
        title=title,
        country="",
        visible=False,
        partition="",
        score=0.0,
        status=RollingExposureTemplateStatus.DRAFT,
    )


class RollingExposureTemplateRule(Protocol):
    """A rule a rolling exposure template must pass. Check returns its problems, or none."""

    def check(self, item: RollingExposureTemplate) -> list[str]: ...


@dataclass
class RollingExposureTemplateCodeLengthRule:
    max_length: int

    def check(self, item: RollingExposureTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExposureTemplateCodePrefixRule:
    prefix: str

    def check(self, item: RollingExposureTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingExposureTemplateVisibleGuardRule:
    limit: float

    def check(self, item: RollingExposureTemplate) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingExposureTemplateTitleLengthRule:
    max_length: int

    def check(self, item: RollingExposureTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExposureTemplateScoreRangeRule:
    min: float
    max: float

    def check(self, item: RollingExposureTemplate) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RollingExposureTemplateRequiredCodeRule:
    message: str

    def check(self, item: RollingExposureTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureTemplateValidator:
    """Runs every rule of a rolling exposure template."""

    rules: list[RollingExposureTemplateRule]

    def validate(self, item: RollingExposureTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingExposureTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExposureTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_exposure_template_validator() -> RollingExposureTemplateValidator:
    return RollingExposureTemplateValidator(
        rules=[RollingExposureTemplateCodeLengthRule(max_length=120), RollingExposureTemplateCodePrefixRule(prefix="ACM"), RollingExposureTemplateVisibleGuardRule(limit=6.1), RollingExposureTemplateTitleLengthRule(max_length=120), RollingExposureTemplateScoreRangeRule(min=5.9, max=3538.7), RollingExposureTemplateRequiredCodeRule(message="rolling exposure template needs a value")],
    )


class RollingExposureTemplateFactor(Protocol):
    """One step of the rolling exposure template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExposureTemplate, value: float) -> float: ...


@dataclass
class FlaggedRollingExposureTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExposureTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingExposureTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExposureTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingExposureTemplateScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: RollingExposureTemplate, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CapRollingExposureTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingExposureTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingExposureTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExposureTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingExposureTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingExposureTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingExposureTemplateEngine:
    """Runs the rolling exposure template steps in order and keeps a trace of each."""

    steps: list[RollingExposureTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingExposureTemplate) -> float:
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

    def evaluate_all(self, items: list[RollingExposureTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_exposure_template_engine(flags: Registry) -> RollingExposureTemplateEngine:
    return RollingExposureTemplateEngine(
        steps=[FlaggedRollingExposureTemplateAdjuster(flags=flags, flag="rolling-exposure-template-scheduled", percent=-2.6), PercentRollingExposureTemplateAdjuster(percent=-1.4), RollingExposureTemplateScoreOffsetAdjuster(weight=1.72), CapRollingExposureTemplateAdjuster(cap=19948.0), TieredRollingExposureTemplateAdjuster(bounds=[1592.0, 7782.0], rates=[1.08, 1.19]), MinimumRollingExposureTemplateAdjuster(minimum=27.3)],
        trace=[],
        floor=3.0,
        ceiling=73657.3,
    )


@dataclass
class RollingExposureTemplateView:
    """How screens and exports show a rolling exposure template."""

    code: str
    title_text: str
    country_text: str
    visible_text: str
    partition: str
    score: str
    status_label: str


def to_rolling_exposure_template_view(item: RollingExposureTemplate) -> RollingExposureTemplateView:
    return RollingExposureTemplateView(
        code=item.code,
        title_text=truncate(item.title, 64),
        country_text=item.country,
        visible_text=f"{item.visible}",
        partition=truncate(item.partition, 80),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_exposure_template_views(items: list[RollingExposureTemplate]) -> list[RollingExposureTemplateView]:
    views: list[RollingExposureTemplateView] = []
    for item in items:
        views.append(to_rolling_exposure_template_view(item))
    return views


def sum_rolling_exposure_template_view(view: RollingExposureTemplateView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class RollingExposureTemplateReport:
    """Totals of rolling exposure templates by country."""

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


def build_rolling_exposure_template_report(
    title: str,
    items: list[RollingExposureTemplate],
    clock: Clock,
) -> RollingExposureTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingExposureTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_exposure_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_rolling_exposure_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
