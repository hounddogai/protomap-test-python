"""Default expectation notices: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.metric.regional_quarantine_variance import (
    regional_quarantine_variance_weight,
)
from acme_data.domains.quality.quarantine.metric.tiered_quarantine_metric import TieredQuarantineMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultExpectationNoticeStatus(StrEnum):
    """Where a default expectation notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultExpectationNotice:
    """A default expectation notice as the expectation team keeps it."""

    code: str
    name: str
    amount: float
    active: bool
    partition: str
    feature_name: str
    reviewer: str
    category: str
    maximum: float
    revision: int
    status: DefaultExpectationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExpectationNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultExpectationNoticeStatus) -> bool:
        match self.status:
            case DefaultExpectationNoticeStatus.REQUESTED:
                return next_ == DefaultExpectationNoticeStatus.REVOKED or next_ == DefaultExpectationNoticeStatus.EXPIRED
            case DefaultExpectationNoticeStatus.GRANTED:
                match next_:
                    case DefaultExpectationNoticeStatus.EXPIRED:
                        return True
                return False
            case DefaultExpectationNoticeStatus.REVOKED:
                match next_:
                    case DefaultExpectationNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultExpectationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default expectation notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(self.maximum * self.amount, 2)

    def copy(self) -> DefaultExpectationNotice:
        return DefaultExpectationNotice(
            code=self.code,
            name=self.name,
            amount=self.amount,
            active=self.active,
            partition=self.partition,
            feature_name=self.feature_name,
            reviewer=self.reviewer,
            category=self.category,
            maximum=self.maximum,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_expectation_notice(code: str, name: str) -> DefaultExpectationNotice:
    """Starts a default expectation notice in status requested."""
    return DefaultExpectationNotice(
        code=code,
        name=name,
        amount=0.0,
        active=False,
        partition="",
        feature_name="",
        reviewer="",
        category="",
        maximum=0.0,
        revision=0,
        status=DefaultExpectationNoticeStatus.REQUESTED,
    )


class DefaultExpectationNoticeRule(Protocol):
    """A rule a default expectation notice must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExpectationNotice) -> list[str]: ...


@dataclass
class DefaultExpectationNoticeRequiredFeatureNameRule:
    message: str

    def check(self, item: DefaultExpectationNotice) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExpectationNoticeRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExpectationNotice) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExpectationNoticeMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExpectationNotice) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExpectationNoticeActiveGuardRule:
    limit: float

    def check(self, item: DefaultExpectationNotice) -> list[str]:
        if item.active and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while active"]
        return []


@dataclass
class DefaultExpectationNoticeCodeLengthRule:
    max_length: int

    def check(self, item: DefaultExpectationNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExpectationNoticeValidator:
    """Runs every rule of a default expectation notice."""

    rules: list[DefaultExpectationNoticeRule]

    def validate(self, item: DefaultExpectationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExpectationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExpectationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_expectation_notice_validator() -> DefaultExpectationNoticeValidator:
    return DefaultExpectationNoticeValidator(
        rules=[DefaultExpectationNoticeRequiredFeatureNameRule(message="default expectation notice needs a value"), DefaultExpectationNoticeRevisionRangeRule(min=64, max=3600), DefaultExpectationNoticeMaximumRangeRule(min=9.1, max=726.2), DefaultExpectationNoticeActiveGuardRule(limit=2.4), DefaultExpectationNoticeCodeLengthRule(max_length=1000)],
    )


class DefaultExpectationNoticeStep(Protocol):
    """One step of the default expectation notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExpectationNotice, value: float) -> float: ...


@dataclass
class TieredDefaultExpectationNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultExpectationNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryDefaultExpectationNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: DefaultExpectationNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultExpectationNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultExpectationNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultExpectationNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultExpectationNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultExpectationNoticeMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: DefaultExpectationNotice, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class MinimumDefaultExpectationNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultExpectationNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultExpectationNoticeEngine:
    """Runs the default expectation notice steps in order and keeps a trace of each."""

    steps: list[DefaultExpectationNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultExpectationNotice) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultExpectationNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_expectation_notice_engine() -> DefaultExpectationNoticeEngine:
    return DefaultExpectationNoticeEngine(
        steps=[TieredDefaultExpectationNoticeAdjuster(bounds=[3933.0, 6520.0, 7654.0, 8017.0], rates=[0.97, 0.98, 1.03, 1.19]), CategoryDefaultExpectationNoticeAdjuster(factors={"north": 0.99, "east": 1.21}), PercentDefaultExpectationNoticeAdjuster(percent=-20.3), CapDefaultExpectationNoticeAdjuster(cap=30842.0), DefaultExpectationNoticeMaximumOffsetAdjuster(weight=0.14), MinimumDefaultExpectationNoticeAdjuster(minimum=9.0)],
        trace=[],
        floor=4.0,
        ceiling=58853.3,
    )


@dataclass
class DefaultExpectationNoticeView:
    """How screens and exports show a default expectation notice."""

    code: str
    name: str
    amount: str
    active_text: str
    partition: str
    feature_name: str
    reviewer_text: str
    category_text: str
    maximum: str
    revision_text: str
    status_label: str


def to_default_expectation_notice_view(item: DefaultExpectationNotice) -> DefaultExpectationNoticeView:
    return DefaultExpectationNoticeView(
        code=item.code,
        name=item.name,
        amount=format(item.amount, ".2f"),
        active_text=f"{item.active}",
        partition=truncate(item.partition, 40),
        feature_name=truncate(item.feature_name, 80),
        reviewer_text=item.reviewer,
        category_text=item.category,
        maximum=format(item.maximum, ".2f"),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_default_expectation_notice_views(
    items: list[DefaultExpectationNotice],
) -> list[DefaultExpectationNoticeView]:
    views: list[DefaultExpectationNoticeView] = []
    for item in items:
        views.append(to_default_expectation_notice_view(item))
    return views


def sum_default_expectation_notice_view(view: DefaultExpectationNoticeView) -> float:
    parsed_amount = float(view.amount)
    parsed_maximum = float(view.maximum)
    parsed_revision = int(view.revision_text)
    return parsed_amount + parsed_maximum + float(parsed_revision)


@dataclass
class DefaultExpectationNoticeReport:
    """Totals of default expectation notices by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_expectation_notice_report(
    title: str,
    items: list[DefaultExpectationNotice],
    clock: Clock,
) -> DefaultExpectationNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultExpectationNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_expectation_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91201.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91201.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_expectation_notice_code(code: str) -> str:
    """Puts a default expectation notice code in its canonical DEN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DEN-"):
        return clean
    return f"DEN-{clean.replace(' ', '-')}"


def summarize_tiered_quarantine_metrics_for_notice(items: list[TieredQuarantineMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_default_expectation_notices_from_metric(
    items: list[TieredQuarantineMetric],
) -> list[DefaultExpectationNotice]:
    out: list[DefaultExpectationNotice] = []
    for item in items:
        derived = new_default_expectation_notice(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_default_expectation_notice(item: DefaultExpectationNotice) -> float:
    return regional_quarantine_variance_weight(5, True)
