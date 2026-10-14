"""Regional parameter estimates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalParameterEstimateStatus(StrEnum):
    """Where a regional parameter estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalParameterEstimate:
    """A regional parameter estimate. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    phone: str
    model_id: str
    column: str
    sample_rate: float
    retries: int
    channel: str
    status: RegionalParameterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterEstimateStatus) -> bool:
        match self.status:
            case RegionalParameterEstimateStatus.IDLE:
                return next_ == RegionalParameterEstimateStatus.STOPPED
            case RegionalParameterEstimateStatus.WARMING:
                return next_ == RegionalParameterEstimateStatus.READY or next_ == RegionalParameterEstimateStatus.STOPPED
            case RegionalParameterEstimateStatus.READY:
                match next_:
                    case RegionalParameterEstimateStatus.STOPPED:
                        return True
                return False
            case RegionalParameterEstimateStatus.DRAINING:
                match next_:
                    case RegionalParameterEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalParameterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(self.sample_rate + float(self.retries), 2)

    def copy(self) -> RegionalParameterEstimate:
        return RegionalParameterEstimate(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            phone=self.phone,
            model_id=self.model_id,
            column=self.column,
            sample_rate=self.sample_rate,
            retries=self.retries,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_parameter_estimate(code: str, label: str) -> RegionalParameterEstimate:
    """Starts a regional parameter estimate in status idle."""
    return RegionalParameterEstimate(
        code=code,
        label=label,
        expires_at=0,
        phone="",
        model_id="",
        column="",
        sample_rate=0.0,
        retries=0,
        channel="",
        status=RegionalParameterEstimateStatus.IDLE,
    )


class RegionalParameterEstimateRule(Protocol):
    """A rule a regional parameter estimate must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterEstimate) -> list[str]: ...


@dataclass
class RegionalParameterEstimatePhoneLengthRule:
    max_length: int

    def check(self, item: RegionalParameterEstimate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterEstimateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalParameterEstimate) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalParameterEstimateCodePrefixRule:
    prefix: str

    def check(self, item: RegionalParameterEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalParameterEstimateRequiredPhoneRule:
    message: str

    def check(self, item: RegionalParameterEstimate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterEstimateValidator:
    """Runs every rule of a regional parameter estimate."""

    rules: list[RegionalParameterEstimateRule]

    def validate(self, item: RegionalParameterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalParameterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_estimate_validator() -> RegionalParameterEstimateValidator:
    return RegionalParameterEstimateValidator(
        rules=[RegionalParameterEstimatePhoneLengthRule(max_length=120), RegionalParameterEstimateRetriesRangeRule(min=3600, max=86400), RegionalParameterEstimateCodePrefixRule(prefix="Q"), RegionalParameterEstimateRequiredPhoneRule(message="regional parameter estimate needs a value")],
    )


class RegionalParameterEstimateAdjuster(Protocol):
    """One step of the regional parameter estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalParameterEstimate, value: float) -> float: ...


@dataclass
class RoundingRegionalParameterEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalParameterEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalParameterEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalParameterEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRegionalParameterEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalParameterEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalParameterEstimateSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: RegionalParameterEstimate, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class RegionalParameterEstimateEngine:
    """Runs the regional parameter estimate steps in order and keeps a trace of each."""

    steps: list[RegionalParameterEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalParameterEstimate) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalParameterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_parameter_estimate_engine() -> RegionalParameterEstimateEngine:
    return RegionalParameterEstimateEngine(
        steps=[RoundingRegionalParameterEstimateAdjuster(step=1.0), TieredRegionalParameterEstimateAdjuster(bounds=[1023.0, 1725.0, 3463.0, 5808.0], rates=[0.92, 0.95, 0.96, 0.82]), CapRegionalParameterEstimateAdjuster(cap=24137.0), RegionalParameterEstimateSampleRateOffsetAdjuster(weight=0.52)],
        trace=[],
        floor=3.7,
        ceiling=51436.8,
    )


@dataclass
class RegionalParameterEstimateView:
    """How screens and exports show a regional parameter estimate."""

    code_text: str
    label: str
    expires_at_text: str
    phone_text: str
    model_id: str
    column_text: str
    sample_rate_text: str
    retries: str
    channel_text: str
    status_label: str


def to_regional_parameter_estimate_view(item: RegionalParameterEstimate) -> RegionalParameterEstimateView:
    return RegionalParameterEstimateView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 40),
        expires_at_text=str(item.expires_at),
        phone_text=item.phone,
        model_id=item.model_id,
        column_text=item.column,
        sample_rate_text=format(item.sample_rate, ".2f"),
        retries=str(item.retries),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_regional_parameter_estimate_views(
    items: list[RegionalParameterEstimate],
) -> list[RegionalParameterEstimateView]:
    views: list[RegionalParameterEstimateView] = []
    for item in items:
        views.append(to_regional_parameter_estimate_view(item))
    return views


def sum_regional_parameter_estimate_view(view: RegionalParameterEstimateView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_retries = int(view.retries)
    return float(parsed_expires_at) + parsed_sample_rate + float(parsed_retries)


@dataclass
class RegionalParameterEstimateReport:
    """Totals of regional parameter estimates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_regional_parameter_estimate_report(
    title: str,
    items: list[RegionalParameterEstimate],
    clock: Clock,
) -> RegionalParameterEstimateReport:
    groups: dict[str, list[RegionalParameterEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalParameterEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RegionalParameterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_parameter_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_parameter_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
