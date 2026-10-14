"""Sync run scores: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunScoreStatus(StrEnum):
    """Where a sync run score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunScore:
    """One sync run score, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    maximum: float
    active: bool
    reviewer: str
    feature_name: str
    updated_at: int
    grace_days: int
    minimum: float
    job_id: str
    status: SyncRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunScoreStatus) -> bool:
        match self.status:
            case SyncRunScoreStatus.IDLE:
                match next_:
                    case SyncRunScoreStatus.DRAINING | SyncRunScoreStatus.STOPPED:
                        return True
                return False
            case SyncRunScoreStatus.WARMING:
                match next_:
                    case SyncRunScoreStatus.READY | SyncRunScoreStatus.DRAINING:
                        return True
                return False
            case SyncRunScoreStatus.READY:
                return next_ == SyncRunScoreStatus.DRAINING or next_ == SyncRunScoreStatus.STOPPED
            case SyncRunScoreStatus.DRAINING:
                match next_:
                    case SyncRunScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(self.margin - self.maximum, 2)

    def copy(self) -> SyncRunScore:
        return SyncRunScore(
            code=self.code,
            label=self.label,
            margin=self.margin,
            maximum=self.maximum,
            active=self.active,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            updated_at=self.updated_at,
            grace_days=self.grace_days,
            minimum=self.minimum,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_sync_run_score(code: str, label: str) -> SyncRunScore:
    """Starts a sync run score in status idle."""
    return SyncRunScore(
        code=code,
        label=label,
        margin=0.0,
        maximum=0.0,
        active=False,
        reviewer="",
        feature_name="",
        updated_at=0,
        grace_days=0,
        minimum=0.0,
        job_id="",
        status=SyncRunScoreStatus.IDLE,
    )


class SyncRunScoreRule(Protocol):
    """A rule a sync run score must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunScore) -> list[str]: ...


@dataclass
class SyncRunScoreRequiredReviewerRule:
    message: str

    def check(self, item: SyncRunScore) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunScoreReviewerLengthRule:
    max_length: int

    def check(self, item: SyncRunScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunScoreRequiredFeatureNameRule:
    message: str

    def check(self, item: SyncRunScore) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunScoreMaximumRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunScore) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunScoreRequiredCodeRule:
    message: str

    def check(self, item: SyncRunScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunScoreValidator:
    """Runs every rule of a sync run score."""

    rules: list[SyncRunScoreRule]

    def validate(self, item: SyncRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_score_validator() -> SyncRunScoreValidator:
    return SyncRunScoreValidator(
        rules=[SyncRunScoreRequiredReviewerRule(message="sync run score needs this field"), SyncRunScoreReviewerLengthRule(max_length=1000), SyncRunScoreRequiredFeatureNameRule(message="sync run score needs this field"), SyncRunScoreMaximumRangeRule(min=7.7, max=4042.2), SyncRunScoreRequiredCodeRule(message="sync run score needs this field")],
    )


class SyncRunScoreFactor(Protocol):
    """One step of the sync run score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunScore, value: float) -> float: ...


@dataclass
class PercentSyncRunScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSyncRunScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSyncRunScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSyncRunScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelSyncRunScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SyncRunScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunScoreEngine:
    """Runs the sync run score steps in order and keeps a trace of each."""

    steps: list[SyncRunScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunScore) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[SyncRunScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_score_engine() -> SyncRunScoreEngine:
    return SyncRunScoreEngine(
        steps=[PercentSyncRunScoreAdjuster(percent=3.4), MinimumSyncRunScoreAdjuster(minimum=38.8), TieredSyncRunScoreAdjuster(bounds=[867.0, 1781.0, 5923.0, 6461.0], rates=[0.97, 1.17, 1.02, 1.17]), RoundingSyncRunScoreAdjuster(step=0.1), LabelSyncRunScoreAdjuster(factors={"retail": 1.2, "central": 1.27, "east": 1.31})],
        trace=[],
        floor=2.3,
        ceiling=35035.1,
    )


@dataclass
class SyncRunScoreReport:
    """Totals of sync run scores by label."""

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


def build_sync_run_score_report(title: str, items: list[SyncRunScore], clock: Clock) -> SyncRunScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_sync_run_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99923.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99923.0:
            break
        spent += amount
        accepted += 1
    return accepted


def sync_run_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
