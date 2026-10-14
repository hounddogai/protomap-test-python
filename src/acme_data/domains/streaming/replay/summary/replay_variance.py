"""Replay variances: the record, its validation rules, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.draft.dead_letter_draft import dead_letter_draft_weight
from acme_data.domains.streaming.dead_letter.draft.dead_letter_score import DeadLetterScore
from acme_data.domains.streaming.replay.baseline.replay_baseline import classify_replay_baseline
from acme_data.domains.streaming.replay.baseline.replay_segment import ReplaySegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayVarianceStatus(StrEnum):
    """Where a replay variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ReplayVariance:
    """The record of a replay variance and its current status."""

    code: str
    label: str
    unit: str
    row_count: int
    grace_days: int
    duration_minutes: int
    checksum: str
    locale: str
    accuracy: float
    version: int
    rate: float
    status: ReplayVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ReplayVarianceStatus) -> bool:
        match self.status:
            case ReplayVarianceStatus.IDLE:
                return next_ == ReplayVarianceStatus.STOPPED
            case ReplayVarianceStatus.WARMING:
                match next_:
                    case ReplayVarianceStatus.DRAINING | ReplayVarianceStatus.STOPPED:
                        return True
                return False
            case ReplayVarianceStatus.READY:
                match next_:
                    case ReplayVarianceStatus.DRAINING | ReplayVarianceStatus.STOPPED:
                        return True
                return False
            case ReplayVarianceStatus.DRAINING:
                match next_:
                    case ReplayVarianceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'replay variance'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.version), 2)

    def copy(self) -> ReplayVariance:
        return ReplayVariance(
            code=self.code,
            label=self.label,
            unit=self.unit,
            row_count=self.row_count,
            grace_days=self.grace_days,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            locale=self.locale,
            accuracy=self.accuracy,
            version=self.version,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_replay_variance(code: str, label: str) -> ReplayVariance:
    """Starts a replay variance in status idle."""
    return ReplayVariance(
        code=code,
        label=label,
        unit="",
        row_count=0,
        grace_days=0,
        duration_minutes=0,
        checksum="",
        locale="",
        accuracy=0.0,
        version=0,
        rate=0.0,
        status=ReplayVarianceStatus.IDLE,
    )


class ReplayVarianceRule(Protocol):
    """A rule a replay variance must pass. Check returns its problems, or none."""

    def check(self, item: ReplayVariance) -> list[str]: ...


@dataclass
class ReplayVarianceRequiredCodeRule:
    message: str

    def check(self, item: ReplayVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayVarianceDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ReplayVariance) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ReplayVarianceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ReplayVariance) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ReplayVarianceValidator:
    """Runs every rule of a replay variance."""

    rules: list[ReplayVarianceRule]

    def validate(self, item: ReplayVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_variance_validator() -> ReplayVarianceValidator:
    return ReplayVarianceValidator(
        rules=[ReplayVarianceRequiredCodeRule(message="replay variance needs a value"), ReplayVarianceDurationMinutesRangeRule(min=255, max=1000), ReplayVarianceGraceDaysRangeRule(min=64, max=80)],
    )


@dataclass
class ReplayVarianceReport:
    """Totals of replay variances by unit."""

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


def build_replay_variance_report(title: str, items: list[ReplayVariance], clock: Clock) -> ReplayVarianceReport:
    groups: dict[str, list[ReplayVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ReplayVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def replay_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47988.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47988.0:
            break
        spent += amount
        accepted += 1
    return accepted


def replay_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_replay_variance(score: float) -> str:
    """Names the band a replay variance score falls in."""
    if score < 29.3:
        return "high"
    if score < 33.0:
        return "watch"
    if score < 39.3:
        return "elevated"
    return "medium"


def summarize_replay_segments_for_variance(items: list[ReplaySegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_replay_variances_from_segment(items: list[ReplaySegment]) -> list[ReplayVariance]:
    out: list[ReplayVariance] = []
    for item in items:
        derived = new_replay_variance(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_replay_variance(item: ReplayVariance) -> str:
    return classify_replay_baseline(item.projected_total())


def summarize_dead_letter_scores_for_variance(items: list[DeadLetterScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_replay_variances_from_score(items: list[DeadLetterScore]) -> list[ReplayVariance]:
    out: list[ReplayVariance] = []
    for item in items:
        derived = new_replay_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_replay_variance(item: ReplayVariance) -> float:
    return dead_letter_draft_weight(7, True)
