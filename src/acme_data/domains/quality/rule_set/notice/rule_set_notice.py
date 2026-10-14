"""Rule set notices: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.quota.adaptive_expectation_quota import AdaptiveExpectationQuota
from acme_data.domains.quality.expectation.quota.tiered_expectation_audit import (
    normalize_tiered_expectation_audit_code,
)
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RuleSetNoticeStatus(StrEnum):
    """Where a rule set notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RuleSetNotice:
    """A rule set notice. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    duration_minutes: int
    ends_at: int
    dataset_id: str
    ceiling: float
    status: RuleSetNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RuleSetNoticeStatus) -> bool:
        match self.status:
            case RuleSetNoticeStatus.NEW:
                return next_ == RuleSetNoticeStatus.QUEUED or next_ == RuleSetNoticeStatus.FAILED
            case RuleSetNoticeStatus.QUEUED:
                match next_:
                    case RuleSetNoticeStatus.RUNNING | RuleSetNoticeStatus.FAILED:
                        return True
                return False
            case RuleSetNoticeStatus.RUNNING:
                return next_ == RuleSetNoticeStatus.DONE
            case RuleSetNoticeStatus.DONE:
                return next_ == RuleSetNoticeStatus.FAILED
        return False

    def move_to(self, next_: RuleSetNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.ends_at) + float(self.duration_minutes), 2)

    def copy(self) -> RuleSetNotice:
        return RuleSetNotice(
            code=self.code,
            title=self.title,
            channel=self.channel,
            duration_minutes=self.duration_minutes,
            ends_at=self.ends_at,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rule_set_notice(code: str, title: str) -> RuleSetNotice:
    """Starts a rule set notice in status new."""
    return RuleSetNotice(
        code=code,
        title=title,
        channel="",
        duration_minutes=0,
        ends_at=0,
        dataset_id="",
        ceiling=0.0,
        status=RuleSetNoticeStatus.NEW,
    )


class RuleSetNoticeRule(Protocol):
    """A rule a rule set notice must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetNotice) -> list[str]: ...


@dataclass
class RuleSetNoticeEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetNotice) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class RuleSetNoticeTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetNoticeRequiredCodeRule:
    message: str

    def check(self, item: RuleSetNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetNoticeValidator:
    """Runs every rule of a rule set notice."""

    rules: list[RuleSetNoticeRule]

    def validate(self, item: RuleSetNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_notice_validator() -> RuleSetNoticeValidator:
    return RuleSetNoticeValidator(
        rules=[RuleSetNoticeEndsAtRangeRule(min=255, max=1000), RuleSetNoticeTitleLengthRule(max_length=80), RuleSetNoticeRequiredCodeRule(message="rule set notice needs a value")],
    )


class RuleSetNoticeFactor(Protocol):
    """One step of the rule set notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetNotice, value: float) -> float: ...


@dataclass
class PercentRuleSetNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelRuleSetNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RuleSetNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRuleSetNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRuleSetNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRuleSetNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetNoticeEngine:
    """Runs the rule set notice steps in order and keeps a trace of each."""

    steps: list[RuleSetNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetNotice) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_notice_engine() -> RuleSetNoticeEngine:
    return RuleSetNoticeEngine(
        steps=[PercentRuleSetNoticeAdjuster(percent=-23.0), ChannelRuleSetNoticeAdjuster(factors={"online": 1.21, "retail": 1.19, "north": 1.0}), CapRuleSetNoticeAdjuster(cap=26377.0), RoundingRuleSetNoticeAdjuster(step=0.1), MinimumRuleSetNoticeAdjuster(minimum=11.3)],
        trace=[],
        floor=3.6,
        ceiling=24233.8,
    )


@dataclass
class RuleSetNoticeView:
    """How screens and exports show a rule set notice."""

    code: str
    title: str
    channel_text: str
    duration_minutes_text: str
    ends_at_text: str
    dataset_id: str
    ceiling: str
    status_label: str


def to_rule_set_notice_view(item: RuleSetNotice) -> RuleSetNoticeView:
    return RuleSetNoticeView(
        code=item.code,
        title=item.title,
        channel_text=item.channel,
        duration_minutes_text=str(item.duration_minutes),
        ends_at_text=str(item.ends_at),
        dataset_id=item.dataset_id,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_notice_views(items: list[RuleSetNotice]) -> list[RuleSetNoticeView]:
    views: list[RuleSetNoticeView] = []
    for item in items:
        views.append(to_rule_set_notice_view(item))
    return views


def sum_rule_set_notice_view(view: RuleSetNoticeView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_ends_at = int(view.ends_at_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_duration_minutes) + float(parsed_ends_at) + parsed_ceiling


def rule_set_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def rule_set_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rule_set_notice(score: float) -> str:
    """Names the band a rule set notice score falls in."""
    if score < 24.3:
        return "critical"
    if score < 60.2:
        return "watch"
    return "elevated"


def summarize_adaptive_expectation_quotas_for_notice(items: list[AdaptiveExpectationQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_rule_set_notices_from_quota(items: list[AdaptiveExpectationQuota]) -> list[RuleSetNotice]:
    out: list[RuleSetNotice] = []
    for item in items:
        derived = new_rule_set_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_rule_set_notice(item: RuleSetNotice) -> str:
    return normalize_tiered_expectation_audit_code(item.code)
