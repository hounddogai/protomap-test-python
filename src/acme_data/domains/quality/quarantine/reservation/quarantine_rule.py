"""Quarantine rules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineRuleStatus(StrEnum):
    """Where a quarantine rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineRule:
    """The record of a quarantine rule and its current status."""

    code: str
    title: str
    updated_at: int
    duration_minutes: int
    freshness_hours: int
    starts_at: int
    visible: bool
    status: QuarantineRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineRuleStatus) -> bool:
        match self.status:
            case QuarantineRuleStatus.OPEN:
                match next_:
                    case QuarantineRuleStatus.REOPENED:
                        return True
                return False
            case QuarantineRuleStatus.IN_REVIEW:
                match next_:
                    case QuarantineRuleStatus.ARCHIVED:
                        return True
                return False
            case QuarantineRuleStatus.RESOLVED:
                return next_ == QuarantineRuleStatus.REOPENED
            case QuarantineRuleStatus.REOPENED:
                match next_:
                    case QuarantineRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'quarantine rule'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.freshness_hours) * float(self.duration_minutes), 2)

    def copy(self) -> QuarantineRule:
        return QuarantineRule(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            duration_minutes=self.duration_minutes,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_rule(code: str, title: str) -> QuarantineRule:
    """Starts a quarantine rule in status open."""
    return QuarantineRule(
        code=code,
        title=title,
        updated_at=0,
        duration_minutes=0,
        freshness_hours=0,
        starts_at=0,
        visible=False,
        status=QuarantineRuleStatus.OPEN,
    )


class QuarantineRuleRule(Protocol):
    """A rule a quarantine rule must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineRule) -> list[str]: ...


@dataclass
class QuarantineRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QuarantineRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class QuarantineRuleVisibleGuardRule:
    limit: int

    def check(self, item: QuarantineRule) -> list[str]:
        if item.visible and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class QuarantineRuleCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineRuleValidator:
    """Runs every rule of a quarantine rule."""

    rules: list[QuarantineRuleRule]

    def validate(self, item: QuarantineRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_rule_validator() -> QuarantineRuleValidator:
    return QuarantineRuleValidator(
        rules=[QuarantineRuleAllowedCodeRule(allowed=["legacy"]), QuarantineRuleVisibleGuardRule(limit=3600), QuarantineRuleCodeLengthRule(max_length=120)],
    )


class QuarantineRuleFactor(Protocol):
    """One step of the quarantine rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineRule, value: float) -> float: ...


@dataclass
class QuarantineRuleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: QuarantineRule, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredQuarantineRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingQuarantineRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentQuarantineRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineRuleEngine:
    """Runs the quarantine rule steps in order and keeps a trace of each."""

    steps: list[QuarantineRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineRule) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[QuarantineRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_rule_engine() -> QuarantineRuleEngine:
    return QuarantineRuleEngine(
        steps=[QuarantineRuleStartsAtOffsetAdjuster(weight=0.53), TieredQuarantineRuleAdjuster(bounds=[7527.0, 9473.0], rates=[0.95, 1.13]), RoundingQuarantineRuleAdjuster(step=0.1), PercentQuarantineRuleAdjuster(percent=24.4)],
        trace=[],
        floor=0.9,
        ceiling=93306.0,
    )


@dataclass
class QuarantineRuleView:
    """How screens and exports show a quarantine rule."""

    code: str
    title_text: str
    updated_at_text: str
    duration_minutes: str
    freshness_hours: str
    starts_at: str
    visible: str
    status_label: str


def to_quarantine_rule_view(item: QuarantineRule) -> QuarantineRuleView:
    return QuarantineRuleView(
        code=item.code,
        title_text=item.title,
        updated_at_text=str(item.updated_at),
        duration_minutes=str(item.duration_minutes),
        freshness_hours=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_rule_views(items: list[QuarantineRule]) -> list[QuarantineRuleView]:
    views: list[QuarantineRuleView] = []
    for item in items:
        views.append(to_quarantine_rule_view(item))
    return views


def sum_quarantine_rule_view(view: QuarantineRuleView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_updated_at) + float(parsed_duration_minutes) + float(parsed_freshness_hours)


@dataclass
class QuarantineRuleReport:
    """Totals of quarantine rules by title."""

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


def build_quarantine_rule_report(title: str, items: list[QuarantineRule], clock: Clock) -> QuarantineRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def quarantine_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_quarantine_rule(score: float) -> str:
    """Names the band a quarantine rule score falls in."""
    if score < 14.8:
        return "critical"
    if score < 29.4:
        return "medium"
    return "low"
