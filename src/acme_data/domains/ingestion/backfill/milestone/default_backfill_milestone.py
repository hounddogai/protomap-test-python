"""Default backfill milestones: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.segment.backfill_segment import BackfillSegment
from acme_data.domains.ingestion.backfill.segment.seasonal_backfill_score import seasonal_backfill_score_bucket
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultBackfillMilestoneStatus(StrEnum):
    """Where a default backfill milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultBackfillMilestone:
    """One default backfill milestone, with what the planners need to act on it."""

    code: str
    label: str
    pinned: bool
    notes: str
    threshold: float
    created_at: int
    status: DefaultBackfillMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBackfillMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultBackfillMilestoneStatus) -> bool:
        match self.status:
            case DefaultBackfillMilestoneStatus.OPEN:
                return next_ == DefaultBackfillMilestoneStatus.RESOLVED or next_ == DefaultBackfillMilestoneStatus.ARCHIVED
            case DefaultBackfillMilestoneStatus.IN_REVIEW:
                return next_ == DefaultBackfillMilestoneStatus.RESOLVED or next_ == DefaultBackfillMilestoneStatus.ARCHIVED
            case DefaultBackfillMilestoneStatus.RESOLVED:
                return next_ == DefaultBackfillMilestoneStatus.ARCHIVED
            case DefaultBackfillMilestoneStatus.REOPENED:
                match next_:
                    case DefaultBackfillMilestoneStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultBackfillMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default backfill milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(self.threshold + float(self.created_at), 2)

    def copy(self) -> DefaultBackfillMilestone:
        return DefaultBackfillMilestone(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            notes=self.notes,
            threshold=self.threshold,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_backfill_milestone(code: str, label: str) -> DefaultBackfillMilestone:
    """Starts a default backfill milestone in status open."""
    return DefaultBackfillMilestone(
        code=code,
        label=label,
        pinned=False,
        notes="",
        threshold=0.0,
        created_at=0,
        status=DefaultBackfillMilestoneStatus.OPEN,
    )


class DefaultBackfillMilestoneRule(Protocol):
    """A rule a default backfill milestone must pass. Check returns its problems, or none."""

    def check(self, item: DefaultBackfillMilestone) -> list[str]: ...


@dataclass
class DefaultBackfillMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultBackfillMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DefaultBackfillMilestoneRequiredLabelRule:
    message: str

    def check(self, item: DefaultBackfillMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBackfillMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: DefaultBackfillMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBackfillMilestonePinnedGuardRule:
    limit: float

    def check(self, item: DefaultBackfillMilestone) -> list[str]:
        if item.pinned and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultBackfillMilestoneValidator:
    """Runs every rule of a default backfill milestone."""

    rules: list[DefaultBackfillMilestoneRule]

    def validate(self, item: DefaultBackfillMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultBackfillMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultBackfillMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_backfill_milestone_validator() -> DefaultBackfillMilestoneValidator:
    return DefaultBackfillMilestoneValidator(
        rules=[DefaultBackfillMilestoneAllowedCodeRule(allowed=[]), DefaultBackfillMilestoneRequiredLabelRule(message="default backfill milestone needs this field"), DefaultBackfillMilestoneLabelLengthRule(max_length=86400), DefaultBackfillMilestonePinnedGuardRule(limit=7.0)],
    )


class DefaultBackfillMilestoneFactor(Protocol):
    """One step of the default backfill milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultBackfillMilestone, value: float) -> float: ...


@dataclass
class FlaggedDefaultBackfillMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultBackfillMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultBackfillMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultBackfillMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultBackfillMilestoneThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: DefaultBackfillMilestone, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class DefaultBackfillMilestoneEngine:
    """Runs the default backfill milestone steps in order and keeps a trace of each."""

    steps: list[DefaultBackfillMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultBackfillMilestone) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[DefaultBackfillMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_backfill_milestone_engine(flags: Registry) -> DefaultBackfillMilestoneEngine:
    return DefaultBackfillMilestoneEngine(
        steps=[FlaggedDefaultBackfillMilestoneAdjuster(flags=flags, flag="default-backfill-milestone-primary", percent=-1.6), TieredDefaultBackfillMilestoneAdjuster(bounds=[1105.0, 5491.0, 7550.0, 7737.0], rates=[1.19, 1.19, 1.0, 0.82]), DefaultBackfillMilestoneThresholdOffsetAdjuster(weight=1.94)],
        trace=[],
        floor=3.1,
        ceiling=21145.2,
    )


def probe_default_backfill_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-backfill-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def default_backfill_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51651.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51651.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_backfill_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_backfill_segments_for_milestone(items: list[BackfillSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_default_backfill_milestones_from_segment(items: list[BackfillSegment]) -> list[DefaultBackfillMilestone]:
    out: list[DefaultBackfillMilestone] = []
    for item in items:
        derived = new_default_backfill_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_default_backfill_milestone(item: DefaultBackfillMilestone) -> str:
    return seasonal_backfill_score_bucket(item.adjusted_value())
