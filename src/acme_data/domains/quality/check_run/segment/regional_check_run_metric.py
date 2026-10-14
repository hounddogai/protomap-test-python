"""Regional check run metrics: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCheckRunMetricStatus(StrEnum):
    """Where a regional check run metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalCheckRunMetric:
    """A regional check run metric as the check run team keeps it."""

    code: str
    title: str
    contact_email: str
    checksum: str
    discount: float
    grace_days: int
    status: RegionalCheckRunMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCheckRunMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalCheckRunMetricStatus) -> bool:
        match self.status:
            case RegionalCheckRunMetricStatus.IDLE:
                match next_:
                    case RegionalCheckRunMetricStatus.READY | RegionalCheckRunMetricStatus.DRAINING:
                        return True
                return False
            case RegionalCheckRunMetricStatus.WARMING:
                match next_:
                    case RegionalCheckRunMetricStatus.READY:
                        return True
                return False
            case RegionalCheckRunMetricStatus.READY:
                return next_ == RegionalCheckRunMetricStatus.STOPPED
            case RegionalCheckRunMetricStatus.DRAINING:
                match next_:
                    case RegionalCheckRunMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCheckRunMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional check run metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional check run metric'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.discount + float(self.grace_days), 2)

    def copy(self) -> RegionalCheckRunMetric:
        return RegionalCheckRunMetric(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            checksum=self.checksum,
            discount=self.discount,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_check_run_metric(code: str, title: str) -> RegionalCheckRunMetric:
    """Starts a regional check run metric in status idle."""
    return RegionalCheckRunMetric(
        code=code,
        title=title,
        contact_email="",
        checksum="",
        discount=0.0,
        grace_days=0,
        status=RegionalCheckRunMetricStatus.IDLE,
    )


class RegionalCheckRunMetricRule(Protocol):
    """A rule a regional check run metric must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCheckRunMetric) -> list[str]: ...


@dataclass
class RegionalCheckRunMetricRequiredCodeRule:
    message: str

    def check(self, item: RegionalCheckRunMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunMetricTitleLengthRule:
    max_length: int

    def check(self, item: RegionalCheckRunMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCheckRunMetricGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCheckRunMetric) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCheckRunMetricRequiredTitleRule:
    message: str

    def check(self, item: RegionalCheckRunMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunMetricRequiredContactEmailRule:
    message: str

    def check(self, item: RegionalCheckRunMetric) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunMetricValidator:
    """Runs every rule of a regional check run metric."""

    rules: list[RegionalCheckRunMetricRule]

    def validate(self, item: RegionalCheckRunMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCheckRunMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCheckRunMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_check_run_metric_validator() -> RegionalCheckRunMetricValidator:
    return RegionalCheckRunMetricValidator(
        rules=[RegionalCheckRunMetricRequiredCodeRule(message="regional check run metric needs this field"), RegionalCheckRunMetricTitleLengthRule(max_length=120), RegionalCheckRunMetricGraceDaysRangeRule(min=80, max=1000), RegionalCheckRunMetricRequiredTitleRule(message="regional check run metric needs an entry"), RegionalCheckRunMetricRequiredContactEmailRule(message="regional check run metric needs this field")],
    )


class RegionalCheckRunMetricStep(Protocol):
    """One step of the regional check run metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCheckRunMetric, value: float) -> float: ...


@dataclass
class TitleRegionalCheckRunMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalCheckRunMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRegionalCheckRunMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCheckRunMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalCheckRunMetricGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: RegionalCheckRunMetric, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class FlaggedRegionalCheckRunMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCheckRunMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalCheckRunMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCheckRunMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalCheckRunMetricEngine:
    """Runs the regional check run metric steps in order and keeps a trace of each."""

    steps: list[RegionalCheckRunMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalCheckRunMetric) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[RegionalCheckRunMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_check_run_metric_engine(flags: Registry) -> RegionalCheckRunMetricEngine:
    return RegionalCheckRunMetricEngine(
        steps=[TitleRegionalCheckRunMetricAdjuster(factors={"online": 0.76, "east": 0.82, "retail": 0.87}), TieredRegionalCheckRunMetricAdjuster(bounds=[2090.0, 5207.0, 7180.0], rates=[1.11, 1.18, 1.14]), RegionalCheckRunMetricGraceDaysOffsetAdjuster(weight=1.37), FlaggedRegionalCheckRunMetricAdjuster(flags=flags, flag="regional-check-run-metric-global", percent=-6.3), CapRegionalCheckRunMetricAdjuster(cap=5894.0)],
        trace=[],
        floor=3.2,
        ceiling=15291.5,
    )


@dataclass
class RegionalCheckRunMetricView:
    """How screens and exports show a regional check run metric."""

    code: str
    title_text: str
    contact_email: str
    checksum_text: str
    discount_text: str
    grace_days: str
    status_label: str


def to_regional_check_run_metric_view(item: RegionalCheckRunMetric) -> RegionalCheckRunMetricView:
    return RegionalCheckRunMetricView(
        code=item.code,
        title_text=item.title,
        contact_email=item.contact_email,
        checksum_text=item.checksum,
        discount_text=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_regional_check_run_metric_views(items: list[RegionalCheckRunMetric]) -> list[RegionalCheckRunMetricView]:
    views: list[RegionalCheckRunMetricView] = []
    for item in items:
        views.append(to_regional_check_run_metric_view(item))
    return views


def sum_regional_check_run_metric_view(view: RegionalCheckRunMetricView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_grace_days = int(view.grace_days)
    return parsed_discount + float(parsed_grace_days)


@dataclass
class RegionalCheckRunMetricReport:
    """Totals of regional check run metrics by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_regional_check_run_metric_report(
    title: str,
    items: list[RegionalCheckRunMetric],
    clock: Clock,
) -> RegionalCheckRunMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalCheckRunMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_check_run_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-check-run-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_check_run_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_check_run_metric_code(code: str) -> str:
    """Puts a regional check run metric code in its canonical RCRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRM-"):
        return clean
    return f"RCRM-{clean.replace(' ', '-')}"
