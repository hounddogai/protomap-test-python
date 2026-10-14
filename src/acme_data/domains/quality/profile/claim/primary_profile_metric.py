"""Primary profile metrics: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.adjustment.seasonal_rule_set_baseline import SeasonalRuleSetBaseline
from acme_data.domains.quality.rule_set.adjustment.seasonal_rule_set_mapping import seasonal_rule_set_mapping_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryProfileMetricStatus(StrEnum):
    """Where a primary profile metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryProfileMetric:
    """A primary profile metric. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    timezone: str
    threshold: float
    status: PrimaryProfileMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfileMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfileMetricStatus) -> bool:
        match self.status:
            case PrimaryProfileMetricStatus.NEW:
                return next_ == PrimaryProfileMetricStatus.RUNNING or next_ == PrimaryProfileMetricStatus.DONE
            case PrimaryProfileMetricStatus.QUEUED:
                match next_:
                    case PrimaryProfileMetricStatus.RUNNING | PrimaryProfileMetricStatus.DONE:
                        return True
                return False
            case PrimaryProfileMetricStatus.RUNNING:
                return next_ == PrimaryProfileMetricStatus.DONE or next_ == PrimaryProfileMetricStatus.FAILED
            case PrimaryProfileMetricStatus.DONE:
                match next_:
                    case PrimaryProfileMetricStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryProfileMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary profile metric'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.quantity) * self.threshold, 2)

    def copy(self) -> PrimaryProfileMetric:
        return PrimaryProfileMetric(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            timezone=self.timezone,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_profile_metric(code: str, name: str) -> PrimaryProfileMetric:
    """Starts a primary profile metric in status new."""
    return PrimaryProfileMetric(
        code=code,
        name=name,
        quantity=0,
        timezone="",
        threshold=0.0,
        status=PrimaryProfileMetricStatus.NEW,
    )


class PrimaryProfileMetricRule(Protocol):
    """A rule a primary profile metric must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfileMetric) -> list[str]: ...


@dataclass
class PrimaryProfileMetricQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryProfileMetric) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class PrimaryProfileMetricCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileMetricRequiredTimezoneRule:
    message: str

    def check(self, item: PrimaryProfileMetric) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileMetricNameLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileMetricValidator:
    """Runs every rule of a primary profile metric."""

    rules: list[PrimaryProfileMetricRule]

    def validate(self, item: PrimaryProfileMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryProfileMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfileMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_metric_validator() -> PrimaryProfileMetricValidator:
    return PrimaryProfileMetricValidator(
        rules=[PrimaryProfileMetricQuantityRangeRule(min=64, max=80), PrimaryProfileMetricCodeLengthRule(max_length=3600), PrimaryProfileMetricRequiredTimezoneRule(message="primary profile metric needs an entry"), PrimaryProfileMetricNameLengthRule(max_length=3600)],
    )


@dataclass
class PrimaryProfileMetricReport:
    """Totals of primary profile metrics by name."""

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


def build_primary_profile_metric_report(
    title: str,
    items: list[PrimaryProfileMetric],
    clock: Clock,
) -> PrimaryProfileMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryProfileMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_profile_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def primary_profile_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_primary_profile_metric_code(code: str) -> str:
    """Puts a primary profile metric code in its canonical PPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPM-"):
        return clean
    return f"PPM-{clean.replace(' ', '-')}"


def summarize_seasonal_rule_set_baselines_for_metric(items: list[SeasonalRuleSetBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_profile_metrics_from_baseline(
    items: list[SeasonalRuleSetBaseline],
) -> list[PrimaryProfileMetric]:
    out: list[PrimaryProfileMetric] = []
    for item in items:
        derived = new_primary_profile_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_primary_profile_metric(item: PrimaryProfileMetric) -> str:
    return seasonal_rule_set_mapping_bucket(item.net_total())
