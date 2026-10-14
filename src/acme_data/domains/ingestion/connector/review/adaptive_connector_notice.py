"""Adaptive connector notices: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.bundle.regional_throttle_metric import (
    RegionalThrottleMetric,
    normalize_regional_throttle_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveConnectorNoticeStatus(StrEnum):
    """Where a adaptive connector notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveConnectorNotice:
    """The record of a adaptive connector notice and its current status."""

    code: str
    title: str
    active: bool
    drift: float
    amount: float
    unit: str
    feature_name: str
    checksum: str
    retries: int
    owner_id: str
    status: AdaptiveConnectorNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConnectorNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConnectorNoticeStatus) -> bool:
        match self.status:
            case AdaptiveConnectorNoticeStatus.DRAFT:
                match next_:
                    case AdaptiveConnectorNoticeStatus.PENDING:
                        return True
                return False
            case AdaptiveConnectorNoticeStatus.PENDING:
                return next_ == AdaptiveConnectorNoticeStatus.ACTIVE
            case AdaptiveConnectorNoticeStatus.ACTIVE:
                match next_:
                    case AdaptiveConnectorNoticeStatus.CLOSED:
                        return True
                return False
            case AdaptiveConnectorNoticeStatus.SUSPENDED:
                return next_ == AdaptiveConnectorNoticeStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveConnectorNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive connector notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.amount * self.drift, 2)

    def copy(self) -> AdaptiveConnectorNotice:
        return AdaptiveConnectorNotice(
            code=self.code,
            title=self.title,
            active=self.active,
            drift=self.drift,
            amount=self.amount,
            unit=self.unit,
            feature_name=self.feature_name,
            checksum=self.checksum,
            retries=self.retries,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_connector_notice(code: str, title: str) -> AdaptiveConnectorNotice:
    """Starts a adaptive connector notice in status draft."""
    return AdaptiveConnectorNotice(
        code=code,
        title=title,
        active=False,
        drift=0.0,
        amount=0.0,
        unit="",
        feature_name="",
        checksum="",
        retries=0,
        owner_id="",
        status=AdaptiveConnectorNoticeStatus.DRAFT,
    )


class AdaptiveConnectorNoticeRule(Protocol):
    """A rule a adaptive connector notice must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConnectorNotice) -> list[str]: ...


@dataclass
class AdaptiveConnectorNoticeCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorNoticeTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorNoticeFeatureNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorNotice) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorNoticeRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveConnectorNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConnectorNoticeRequiredUnitRule:
    message: str

    def check(self, item: AdaptiveConnectorNotice) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConnectorNoticeValidator:
    """Runs every rule of a adaptive connector notice."""

    rules: list[AdaptiveConnectorNoticeRule]

    def validate(self, item: AdaptiveConnectorNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveConnectorNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConnectorNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_connector_notice_validator() -> AdaptiveConnectorNoticeValidator:
    return AdaptiveConnectorNoticeValidator(
        rules=[AdaptiveConnectorNoticeCodeLengthRule(max_length=3600), AdaptiveConnectorNoticeTitleLengthRule(max_length=120), AdaptiveConnectorNoticeFeatureNameLengthRule(max_length=80), AdaptiveConnectorNoticeRequiredTitleRule(message="adaptive connector notice needs an entry"), AdaptiveConnectorNoticeRequiredUnitRule(message="adaptive connector notice needs this field")],
    )


class AdaptiveConnectorNoticeAdjuster(Protocol):
    """One step of the adaptive connector notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConnectorNotice, value: float) -> float: ...


@dataclass
class UnitAdaptiveConnectorNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AdaptiveConnectorNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveConnectorNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveConnectorNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveConnectorNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConnectorNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveConnectorNoticeDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: AdaptiveConnectorNotice, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class MinimumAdaptiveConnectorNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveConnectorNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveConnectorNoticeEngine:
    """Runs the adaptive connector notice steps in order and keeps a trace of each."""

    steps: list[AdaptiveConnectorNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveConnectorNotice) -> float:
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

    def evaluate_all(self, items: list[AdaptiveConnectorNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_connector_notice_engine() -> AdaptiveConnectorNoticeEngine:
    return AdaptiveConnectorNoticeEngine(
        steps=[UnitAdaptiveConnectorNoticeAdjuster(factors={"north": 1.14, "east": 1.14, "central": 1.19}), CapAdaptiveConnectorNoticeAdjuster(cap=5796.0), PercentAdaptiveConnectorNoticeAdjuster(percent=-11.6), AdaptiveConnectorNoticeDriftOffsetAdjuster(weight=0.95), MinimumAdaptiveConnectorNoticeAdjuster(minimum=5.8)],
        trace=[],
        floor=2.8,
        ceiling=68883.0,
    )


@dataclass
class AdaptiveConnectorNoticeReport:
    """Totals of adaptive connector notices by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_adaptive_connector_notice_report(
    title: str,
    items: list[AdaptiveConnectorNotice],
    clock: Clock,
) -> AdaptiveConnectorNoticeReport:
    groups: dict[str, list[AdaptiveConnectorNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveConnectorNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return AdaptiveConnectorNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_connector_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def adaptive_connector_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31122.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31122.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_throttle_metrics_for_notice(items: list[RegionalThrottleMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_adaptive_connector_notices_from_metric(
    items: list[RegionalThrottleMetric],
) -> list[AdaptiveConnectorNotice]:
    out: list[AdaptiveConnectorNotice] = []
    for item in items:
        derived = new_adaptive_connector_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_adaptive_connector_notice(item: AdaptiveConnectorNotice) -> str:
    return normalize_regional_throttle_metric_code(item.code)
