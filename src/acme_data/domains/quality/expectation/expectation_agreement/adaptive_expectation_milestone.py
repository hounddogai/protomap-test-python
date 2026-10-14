"""Adaptive expectation milestones: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveExpectationMilestoneStatus(StrEnum):
    """Where a adaptive expectation milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveExpectationMilestone:
    """One adaptive expectation milestone, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    created_at: int
    locale: str
    model_id: str
    ratio: float
    starts_at: int
    checksum: str
    score: float
    status: AdaptiveExpectationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExpectationMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExpectationMilestoneStatus) -> bool:
        match self.status:
            case AdaptiveExpectationMilestoneStatus.CREATED:
                match next_:
                    case AdaptiveExpectationMilestoneStatus.RETIRED:
                        return True
                return False
            case AdaptiveExpectationMilestoneStatus.VALIDATED:
                match next_:
                    case AdaptiveExpectationMilestoneStatus.PUBLISHED | AdaptiveExpectationMilestoneStatus.RETIRED:
                        return True
                return False
            case AdaptiveExpectationMilestoneStatus.PUBLISHED:
                return next_ == AdaptiveExpectationMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveExpectationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive expectation milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) - self.score, 2)

    def copy(self) -> AdaptiveExpectationMilestone:
        return AdaptiveExpectationMilestone(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            created_at=self.created_at,
            locale=self.locale,
            model_id=self.model_id,
            ratio=self.ratio,
            starts_at=self.starts_at,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_expectation_milestone(code: str, name: str) -> AdaptiveExpectationMilestone:
    """Starts a adaptive expectation milestone in status created."""
    return AdaptiveExpectationMilestone(
        code=code,
        name=name,
        batch_size=0,
        created_at=0,
        locale="",
        model_id="",
        ratio=0.0,
        starts_at=0,
        checksum="",
        score=0.0,
        status=AdaptiveExpectationMilestoneStatus.CREATED,
    )


class AdaptiveExpectationMilestoneRule(Protocol):
    """A rule a adaptive expectation milestone must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExpectationMilestone) -> list[str]: ...


@dataclass
class AdaptiveExpectationMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveExpectationMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveExpectationMilestoneRequiredNameRule:
    message: str

    def check(self, item: AdaptiveExpectationMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExpectationMilestone) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExpectationMilestoneValidator:
    """Runs every rule of a adaptive expectation milestone."""

    rules: list[AdaptiveExpectationMilestoneRule]

    def validate(self, item: AdaptiveExpectationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExpectationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExpectationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_expectation_milestone_validator() -> AdaptiveExpectationMilestoneValidator:
    return AdaptiveExpectationMilestoneValidator(
        rules=[AdaptiveExpectationMilestoneCodePrefixRule(prefix="OPS"), AdaptiveExpectationMilestoneRequiredNameRule(message="adaptive expectation milestone needs a value"), AdaptiveExpectationMilestoneStartsAtRangeRule(min=64, max=86400)],
    )


class AdaptiveExpectationMilestoneFactor(Protocol):
    """One step of the adaptive expectation milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExpectationMilestone, value: float) -> float: ...


@dataclass
class AdaptiveExpectationMilestoneScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: AdaptiveExpectationMilestone, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedAdaptiveExpectationMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExpectationMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveExpectationMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExpectationMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveExpectationMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExpectationMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveExpectationMilestoneEngine:
    """Runs the adaptive expectation milestone steps in order and keeps a trace of each."""

    steps: list[AdaptiveExpectationMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveExpectationMilestone) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[AdaptiveExpectationMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_expectation_milestone_engine(flags: Registry) -> AdaptiveExpectationMilestoneEngine:
    return AdaptiveExpectationMilestoneEngine(
        steps=[AdaptiveExpectationMilestoneScoreOffsetAdjuster(weight=0.69), FlaggedAdaptiveExpectationMilestoneAdjuster(flags=flags, flag="adaptive-expectation-milestone-default", percent=-2.6), CapAdaptiveExpectationMilestoneAdjuster(cap=20654.0), MinimumAdaptiveExpectationMilestoneAdjuster(minimum=40.6)],
        trace=[],
        floor=1.4,
        ceiling=87159.3,
    )


@dataclass
class AdaptiveExpectationMilestoneView:
    """How screens and exports show a adaptive expectation milestone."""

    code: str
    name: str
    batch_size: str
    created_at_text: str
    locale: str
    model_id: str
    ratio: str
    starts_at: str
    checksum_text: str
    score: str
    status_label: str


def to_adaptive_expectation_milestone_view(item: AdaptiveExpectationMilestone) -> AdaptiveExpectationMilestoneView:
    return AdaptiveExpectationMilestoneView(
        code=item.code,
        name=item.name,
        batch_size=str(item.batch_size),
        created_at_text=str(item.created_at),
        locale=truncate(item.locale, 120),
        model_id=truncate(item.model_id, 40),
        ratio=format(item.ratio, ".2f"),
        starts_at=str(item.starts_at),
        checksum_text=item.checksum,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_expectation_milestone_views(
    items: list[AdaptiveExpectationMilestone],
) -> list[AdaptiveExpectationMilestoneView]:
    views: list[AdaptiveExpectationMilestoneView] = []
    for item in items:
        views.append(to_adaptive_expectation_milestone_view(item))
    return views


def sum_adaptive_expectation_milestone_view(view: AdaptiveExpectationMilestoneView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_created_at = int(view.created_at_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_batch_size) + float(parsed_created_at) + parsed_ratio


@dataclass
class AdaptiveExpectationMilestoneReport:
    """Totals of adaptive expectation milestones by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_adaptive_expectation_milestone_report(
    title: str,
    items: list[AdaptiveExpectationMilestone],
    clock: Clock,
) -> AdaptiveExpectationMilestoneReport:
    groups: dict[str, list[AdaptiveExpectationMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveExpectationMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return AdaptiveExpectationMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_expectation_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_adaptive_expectation_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_expectation_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-expectation-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_expectation_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
