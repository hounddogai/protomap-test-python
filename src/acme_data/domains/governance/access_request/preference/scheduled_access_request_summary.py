"""Scheduled access request summaries: the record, its validation rules, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.slot.adaptive_masking_rule_slot import (
    adaptive_masking_rule_slot_bucket,
)
from acme_data.domains.governance.masking_rule.slot.manual_masking_rule_plan import ManualMaskingRulePlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledAccessRequestSummaryStatus(StrEnum):
    """Where a scheduled access request summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledAccessRequestSummary:
    """The record of a scheduled access request summary and its current status."""

    code: str
    label: str
    column: str
    expires_at: int
    attempts: int
    window_days: int
    score: float
    limit: int
    status: ScheduledAccessRequestSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAccessRequestSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAccessRequestSummaryStatus) -> bool:
        match self.status:
            case ScheduledAccessRequestSummaryStatus.IDLE:
                match next_:
                    case ScheduledAccessRequestSummaryStatus.WARMING:
                        return True
                return False
            case ScheduledAccessRequestSummaryStatus.WARMING:
                return next_ == ScheduledAccessRequestSummaryStatus.DRAINING
            case ScheduledAccessRequestSummaryStatus.READY:
                return next_ == ScheduledAccessRequestSummaryStatus.DRAINING or next_ == ScheduledAccessRequestSummaryStatus.STOPPED
            case ScheduledAccessRequestSummaryStatus.DRAINING:
                return next_ == ScheduledAccessRequestSummaryStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledAccessRequestSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled access request summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(float(self.limit) * float(self.window_days), 2)

    def copy(self) -> ScheduledAccessRequestSummary:
        return ScheduledAccessRequestSummary(
            code=self.code,
            label=self.label,
            column=self.column,
            expires_at=self.expires_at,
            attempts=self.attempts,
            window_days=self.window_days,
            score=self.score,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_access_request_summary(code: str, label: str) -> ScheduledAccessRequestSummary:
    """Starts a scheduled access request summary in status idle."""
    return ScheduledAccessRequestSummary(
        code=code,
        label=label,
        column="",
        expires_at=0,
        attempts=0,
        window_days=0,
        score=0.0,
        limit=0,
        status=ScheduledAccessRequestSummaryStatus.IDLE,
    )


class ScheduledAccessRequestSummaryRule(Protocol):
    """A rule a scheduled access request summary must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAccessRequestSummary) -> list[str]: ...


@dataclass
class ScheduledAccessRequestSummaryLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledAccessRequestSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAccessRequestSummaryScoreRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledAccessRequestSummary) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledAccessRequestSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledAccessRequestSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledAccessRequestSummaryValidator:
    """Runs every rule of a scheduled access request summary."""

    rules: list[ScheduledAccessRequestSummaryRule]

    def validate(self, item: ScheduledAccessRequestSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledAccessRequestSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAccessRequestSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_access_request_summary_validator() -> ScheduledAccessRequestSummaryValidator:
    return ScheduledAccessRequestSummaryValidator(
        rules=[ScheduledAccessRequestSummaryLabelLengthRule(max_length=80), ScheduledAccessRequestSummaryScoreRangeRule(min=3.8, max=2197.3), ScheduledAccessRequestSummaryCodePrefixRule(prefix="Q")],
    )


class ScheduledAccessRequestSummaryAdjuster(Protocol):
    """One step of the scheduled access request summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAccessRequestSummary, value: float) -> float: ...


@dataclass
class PercentScheduledAccessRequestSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledAccessRequestSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelScheduledAccessRequestSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledAccessRequestSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledAccessRequestSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledAccessRequestSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledAccessRequestSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledAccessRequestSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledAccessRequestSummaryEngine:
    """Runs the scheduled access request summary steps in order and keeps a trace of each."""

    steps: list[ScheduledAccessRequestSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledAccessRequestSummary) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ScheduledAccessRequestSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_access_request_summary_engine() -> ScheduledAccessRequestSummaryEngine:
    return ScheduledAccessRequestSummaryEngine(
        steps=[PercentScheduledAccessRequestSummaryAdjuster(percent=-18.7), LabelScheduledAccessRequestSummaryAdjuster(factors={"north": 0.73, "west": 0.9}), RoundingScheduledAccessRequestSummaryAdjuster(step=5.0), MinimumScheduledAccessRequestSummaryAdjuster(minimum=28.9)],
        trace=[],
        floor=3.7,
        ceiling=91052.4,
    )


@dataclass
class ScheduledAccessRequestSummaryView:
    """How screens and exports show a scheduled access request summary."""

    code: str
    label_text: str
    column: str
    expires_at: str
    attempts: str
    window_days: str
    score_text: str
    limit: str
    status_label: str


def to_scheduled_access_request_summary_view(
    item: ScheduledAccessRequestSummary,
) -> ScheduledAccessRequestSummaryView:
    return ScheduledAccessRequestSummaryView(
        code=item.code,
        label_text=truncate(item.label, 120),
        column=truncate(item.column, 120),
        expires_at=str(item.expires_at),
        attempts=str(item.attempts),
        window_days=str(item.window_days),
        score_text=format(item.score, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_access_request_summary_views(
    items: list[ScheduledAccessRequestSummary],
) -> list[ScheduledAccessRequestSummaryView]:
    views: list[ScheduledAccessRequestSummaryView] = []
    for item in items:
        views.append(to_scheduled_access_request_summary_view(item))
    return views


def sum_scheduled_access_request_summary_view(view: ScheduledAccessRequestSummaryView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_attempts = int(view.attempts)
    parsed_window_days = int(view.window_days)
    return float(parsed_expires_at) + float(parsed_attempts) + float(parsed_window_days)


@dataclass
class ScheduledAccessRequestSummaryReport:
    """Totals of scheduled access request summaries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_access_request_summary_report(
    title: str,
    items: list[ScheduledAccessRequestSummary],
    clock: Clock,
) -> ScheduledAccessRequestSummaryReport:
    groups: dict[str, list[ScheduledAccessRequestSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledAccessRequestSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ScheduledAccessRequestSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_access_request_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def scheduled_access_request_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79483.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79483.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_masking_rule_plans_for_summary(items: list[ManualMaskingRulePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_scheduled_access_request_summaries_from_plan(
    items: list[ManualMaskingRulePlan],
) -> list[ScheduledAccessRequestSummary]:
    out: list[ScheduledAccessRequestSummary] = []
    for item in items:
        derived = new_scheduled_access_request_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_scheduled_access_request_summary(item: ScheduledAccessRequestSummary) -> str:
    return adaptive_masking_rule_slot_bucket(item.net_value())
