"""Scheduled experiment notices: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_override.regional_metric_forecast import (
    normalize_regional_metric_forecast_code,
)
from acme_data.domains.experimentation.metric.metric_override.tiered_metric_override import TieredMetricOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledExperimentNoticeStatus(StrEnum):
    """Where a scheduled experiment notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledExperimentNotice:
    """One scheduled experiment notice, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    budget: float
    drift: float
    job_id: str
    source: str
    expires_at: int
    margin: float
    status: ScheduledExperimentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExperimentNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledExperimentNoticeStatus) -> bool:
        match self.status:
            case ScheduledExperimentNoticeStatus.PROPOSED:
                match next_:
                    case ScheduledExperimentNoticeStatus.APPROVED | ScheduledExperimentNoticeStatus.REJECTED:
                        return True
                return False
            case ScheduledExperimentNoticeStatus.APPROVED:
                match next_:
                    case ScheduledExperimentNoticeStatus.REJECTED | ScheduledExperimentNoticeStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledExperimentNoticeStatus.REJECTED:
                return next_ == ScheduledExperimentNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledExperimentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled experiment notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'scheduled experiment notice'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.drift - self.budget, 2)

    def copy(self) -> ScheduledExperimentNotice:
        return ScheduledExperimentNotice(
            code=self.code,
            label=self.label,
            column=self.column,
            budget=self.budget,
            drift=self.drift,
            job_id=self.job_id,
            source=self.source,
            expires_at=self.expires_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_experiment_notice(code: str, label: str) -> ScheduledExperimentNotice:
    """Starts a scheduled experiment notice in status proposed."""
    return ScheduledExperimentNotice(
        code=code,
        label=label,
        column="",
        budget=0.0,
        drift=0.0,
        job_id="",
        source="",
        expires_at=0,
        margin=0.0,
        status=ScheduledExperimentNoticeStatus.PROPOSED,
    )


class ScheduledExperimentNoticeRule(Protocol):
    """A rule a scheduled experiment notice must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExperimentNotice) -> list[str]: ...


@dataclass
class ScheduledExperimentNoticeRequiredColumnRule:
    message: str

    def check(self, item: ScheduledExperimentNotice) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentNoticeRequiredCodeRule:
    message: str

    def check(self, item: ScheduledExperimentNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentNoticeMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledExperimentNotice) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExperimentNoticeValidator:
    """Runs every rule of a scheduled experiment notice."""

    rules: list[ScheduledExperimentNoticeRule]

    def validate(self, item: ScheduledExperimentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExperimentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExperimentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_experiment_notice_validator() -> ScheduledExperimentNoticeValidator:
    return ScheduledExperimentNoticeValidator(
        rules=[ScheduledExperimentNoticeRequiredColumnRule(message="scheduled experiment notice needs an entry"), ScheduledExperimentNoticeRequiredCodeRule(message="scheduled experiment notice needs a value"), ScheduledExperimentNoticeMarginRangeRule(min=2.7, max=4311.1)],
    )


@dataclass
class ScheduledExperimentNoticeReport:
    """Totals of scheduled experiment notices by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_scheduled_experiment_notice_report(
    title: str,
    items: list[ScheduledExperimentNotice],
    clock: Clock,
) -> ScheduledExperimentNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledExperimentNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_experiment_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_experiment_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83338.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83338.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_metric_overrides_for_notice(items: list[TieredMetricOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_experiment_notices_from_override(
    items: list[TieredMetricOverride],
) -> list[ScheduledExperimentNotice]:
    out: list[ScheduledExperimentNotice] = []
    for item in items:
        derived = new_scheduled_experiment_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_scheduled_experiment_notice(item: ScheduledExperimentNotice) -> str:
    return normalize_regional_metric_forecast_code(item.code)
