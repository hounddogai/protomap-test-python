"""Fallback connector summaries: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.policy.throttle_policy import (
    ThrottlePolicy,
    normalize_throttle_policy_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackConnectorSummaryStatus(StrEnum):
    """Where a fallback connector summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackConnectorSummary:
    """A fallback connector summary as the connector team keeps it."""

    code: str
    name: str
    title: str
    grace_days: int
    sample_rate: float
    status: FallbackConnectorSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConnectorSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackConnectorSummaryStatus) -> bool:
        match self.status:
            case FallbackConnectorSummaryStatus.DRAFT:
                return next_ == FallbackConnectorSummaryStatus.PENDING
            case FallbackConnectorSummaryStatus.PENDING:
                return next_ == FallbackConnectorSummaryStatus.SUSPENDED or next_ == FallbackConnectorSummaryStatus.CLOSED
            case FallbackConnectorSummaryStatus.ACTIVE:
                return next_ == FallbackConnectorSummaryStatus.CLOSED
            case FallbackConnectorSummaryStatus.SUSPENDED:
                return next_ == FallbackConnectorSummaryStatus.CLOSED
        return False

    def move_to(self, next_: FallbackConnectorSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback connector summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback connector summary'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.sample_rate + float(self.grace_days), 2)

    def copy(self) -> FallbackConnectorSummary:
        return FallbackConnectorSummary(
            code=self.code,
            name=self.name,
            title=self.title,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_connector_summary(code: str, name: str) -> FallbackConnectorSummary:
    """Starts a fallback connector summary in status draft."""
    return FallbackConnectorSummary(
        code=code,
        name=name,
        title="",
        grace_days=0,
        sample_rate=0.0,
        status=FallbackConnectorSummaryStatus.DRAFT,
    )


class FallbackConnectorSummaryRule(Protocol):
    """A rule a fallback connector summary must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConnectorSummary) -> list[str]: ...


@dataclass
class FallbackConnectorSummaryRequiredTitleRule:
    message: str

    def check(self, item: FallbackConnectorSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConnectorSummarySampleRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackConnectorSummary) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConnectorSummaryTitleLengthRule:
    max_length: int

    def check(self, item: FallbackConnectorSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConnectorSummaryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackConnectorSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class FallbackConnectorSummaryCodePrefixRule:
    prefix: str

    def check(self, item: FallbackConnectorSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackConnectorSummaryValidator:
    """Runs every rule of a fallback connector summary."""

    rules: list[FallbackConnectorSummaryRule]

    def validate(self, item: FallbackConnectorSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackConnectorSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConnectorSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_connector_summary_validator() -> FallbackConnectorSummaryValidator:
    return FallbackConnectorSummaryValidator(
        rules=[FallbackConnectorSummaryRequiredTitleRule(message="fallback connector summary needs this field"), FallbackConnectorSummarySampleRateRangeRule(min=2.6, max=3683.7), FallbackConnectorSummaryTitleLengthRule(max_length=80), FallbackConnectorSummaryAllowedTitleRule(allowed=["tiered", "global"]), FallbackConnectorSummaryCodePrefixRule(prefix="X")],
    )


class FallbackConnectorSummaryModifier(Protocol):
    """One step of the fallback connector summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackConnectorSummary, value: float) -> float: ...


@dataclass
class TieredFallbackConnectorSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackConnectorSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackConnectorSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackConnectorSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackConnectorSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackConnectorSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackConnectorSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackConnectorSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameFallbackConnectorSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackConnectorSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFallbackConnectorSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackConnectorSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackConnectorSummaryEngine:
    """Runs the fallback connector summary steps in order and keeps a trace of each."""

    steps: list[FallbackConnectorSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackConnectorSummary) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackConnectorSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_connector_summary_engine(flags: Registry) -> FallbackConnectorSummaryEngine:
    return FallbackConnectorSummaryEngine(
        steps=[TieredFallbackConnectorSummaryAdjuster(bounds=[930.0, 983.0, 4568.0], rates=[0.96, 0.96, 1.08]), FlaggedFallbackConnectorSummaryAdjuster(flags=flags, flag="fallback-connector-summary-tiered", percent=-5.3), RoundingFallbackConnectorSummaryAdjuster(step=0.1), PercentFallbackConnectorSummaryAdjuster(percent=-20.9), NameFallbackConnectorSummaryAdjuster(factors={"central": 0.8, "south": 1.37}), CapFallbackConnectorSummaryAdjuster(cap=24485.0)],
        trace=[],
        floor=2.7,
        ceiling=8962.4,
    )


@dataclass
class FallbackConnectorSummaryView:
    """How screens and exports show a fallback connector summary."""

    code: str
    name: str
    title_text: str
    grace_days: str
    sample_rate: str
    status_label: str


def to_fallback_connector_summary_view(item: FallbackConnectorSummary) -> FallbackConnectorSummaryView:
    return FallbackConnectorSummaryView(
        code=item.code,
        name=item.name,
        title_text=item.title,
        grace_days=str(item.grace_days),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_connector_summary_views(
    items: list[FallbackConnectorSummary],
) -> list[FallbackConnectorSummaryView]:
    views: list[FallbackConnectorSummaryView] = []
    for item in items:
        views.append(to_fallback_connector_summary_view(item))
    return views


def sum_fallback_connector_summary_view(view: FallbackConnectorSummaryView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_grace_days) + parsed_sample_rate


@dataclass
class FallbackConnectorSummaryReport:
    """Totals of fallback connector summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_fallback_connector_summary_report(
    title: str,
    items: list[FallbackConnectorSummary],
    clock: Clock,
) -> FallbackConnectorSummaryReport:
    groups: dict[str, list[FallbackConnectorSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackConnectorSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return FallbackConnectorSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_connector_summary_code(code: str) -> str:
    """Puts a fallback connector summary code in its canonical FCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCS-"):
        return clean
    return f"FCS-{clean.replace(' ', '-')}"


def fallback_connector_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def fallback_connector_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_fallback_connector_summary(score: float) -> str:
    """Names the band a fallback connector summary score falls in."""
    if score < 11.9:
        return "high"
    if score < 31.6:
        return "ok"
    if score < 97.7:
        return "elevated"
    return "critical"


def summarize_throttle_policies_for_summary(items: list[ThrottlePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_fallback_connector_summaries_from_policy(items: list[ThrottlePolicy]) -> list[FallbackConnectorSummary]:
    out: list[FallbackConnectorSummary] = []
    for item in items:
        derived = new_fallback_connector_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_fallback_connector_summary(item: FallbackConnectorSummary) -> str:
    return normalize_throttle_policy_code(item.code)
