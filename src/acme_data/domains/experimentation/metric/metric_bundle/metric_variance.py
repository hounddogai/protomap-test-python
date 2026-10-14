"""Metric variances: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MetricVarianceStatus(StrEnum):
    """Where a metric variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MetricVariance:
    """A metric variance. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    retries: int
    summary: str
    region: str
    drift: float
    ends_at: int
    active: bool
    budget: float
    source: str
    status: MetricVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MetricVarianceStatus) -> bool:
        match self.status:
            case MetricVarianceStatus.REQUESTED:
                match next_:
                    case MetricVarianceStatus.GRANTED:
                        return True
                return False
            case MetricVarianceStatus.GRANTED:
                match next_:
                    case MetricVarianceStatus.REVOKED | MetricVarianceStatus.EXPIRED:
                        return True
                return False
            case MetricVarianceStatus.REVOKED:
                match next_:
                    case MetricVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'metric variance'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.retries) + float(self.ends_at), 2)

    def copy(self) -> MetricVariance:
        return MetricVariance(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            retries=self.retries,
            summary=self.summary,
            region=self.region,
            drift=self.drift,
            ends_at=self.ends_at,
            active=self.active,
            budget=self.budget,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_metric_variance(code: str, title: str) -> MetricVariance:
    """Starts a metric variance in status requested."""
    return MetricVariance(
        code=code,
        title=title,
        pinned=False,
        retries=0,
        summary="",
        region="",
        drift=0.0,
        ends_at=0,
        active=False,
        budget=0.0,
        source="",
        status=MetricVarianceStatus.REQUESTED,
    )


class MetricVarianceRule(Protocol):
    """A rule a metric variance must pass. Check returns its problems, or none."""

    def check(self, item: MetricVariance) -> list[str]: ...


@dataclass
class MetricVarianceRequiredTitleRule:
    message: str

    def check(self, item: MetricVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricVarianceRegionLengthRule:
    max_length: int

    def check(self, item: MetricVariance) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricVarianceRequiredRegionRule:
    message: str

    def check(self, item: MetricVariance) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricVarianceTitleLengthRule:
    max_length: int

    def check(self, item: MetricVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricVarianceValidator:
    """Runs every rule of a metric variance."""

    rules: list[MetricVarianceRule]

    def validate(self, item: MetricVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_variance_validator() -> MetricVarianceValidator:
    return MetricVarianceValidator(
        rules=[MetricVarianceRequiredTitleRule(message="metric variance needs this field"), MetricVarianceRegionLengthRule(max_length=120), MetricVarianceRequiredRegionRule(message="metric variance needs a value"), MetricVarianceTitleLengthRule(max_length=16)],
    )


class MetricVarianceModifier(Protocol):
    """One step of the metric variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricVariance, value: float) -> float: ...


@dataclass
class FlaggedMetricVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMetricVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MetricVarianceDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: MetricVariance, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class MetricVarianceEngine:
    """Runs the metric variance steps in order and keeps a trace of each."""

    steps: list[MetricVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MetricVariance) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_metric_variance_engine(flags: Registry) -> MetricVarianceEngine:
    return MetricVarianceEngine(
        steps=[FlaggedMetricVarianceAdjuster(flags=flags, flag="metric-variance-adaptive", percent=-1.1), TieredMetricVarianceAdjuster(bounds=[4649.0, 6379.0], rates=[0.97, 1.19]), MetricVarianceDriftOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=3.8,
        ceiling=41166.6,
    )


@dataclass
class MetricVarianceReport:
    """Totals of metric variances by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_metric_variance_report(title: str, items: list[MetricVariance], clock: Clock) -> MetricVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return MetricVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def metric_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_metric_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
