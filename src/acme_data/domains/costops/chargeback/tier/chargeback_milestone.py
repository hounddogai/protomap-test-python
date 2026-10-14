"""Chargeback milestones: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ChargebackMilestoneStatus(StrEnum):
    """Where a chargeback milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ChargebackMilestone:
    """The record of a chargeback milestone and its current status."""

    code: str
    title: str
    duration_minutes: int
    bytes_scanned: int
    category: str
    minimum: float
    attempts: int
    watermark: int
    maximum: float
    active: bool
    region: str
    status: ChargebackMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ChargebackMilestoneStatus) -> bool:
        match self.status:
            case ChargebackMilestoneStatus.PLANNED:
                match next_:
                    case ChargebackMilestoneStatus.COMPLETED | ChargebackMilestoneStatus.CANCELLED:
                        return True
                return False
            case ChargebackMilestoneStatus.SCHEDULED:
                return next_ == ChargebackMilestoneStatus.COMPLETED
            case ChargebackMilestoneStatus.IN_PROGRESS:
                match next_:
                    case ChargebackMilestoneStatus.CANCELLED:
                        return True
                return False
            case ChargebackMilestoneStatus.COMPLETED:
                return next_ == ChargebackMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: ChargebackMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'chargeback milestone'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.maximum * float(self.duration_minutes), 2)

    def copy(self) -> ChargebackMilestone:
        return ChargebackMilestone(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            bytes_scanned=self.bytes_scanned,
            category=self.category,
            minimum=self.minimum,
            attempts=self.attempts,
            watermark=self.watermark,
            maximum=self.maximum,
            active=self.active,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_chargeback_milestone(code: str, title: str) -> ChargebackMilestone:
    """Starts a chargeback milestone in status planned."""
    return ChargebackMilestone(
        code=code,
        title=title,
        duration_minutes=0,
        bytes_scanned=0,
        category="",
        minimum=0.0,
        attempts=0,
        watermark=0,
        maximum=0.0,
        active=False,
        region="",
        status=ChargebackMilestoneStatus.PLANNED,
    )


class ChargebackMilestoneRule(Protocol):
    """A rule a chargeback milestone must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackMilestone) -> list[str]: ...


@dataclass
class ChargebackMilestoneActiveGuardRule:
    limit: int

    def check(self, item: ChargebackMilestone) -> list[str]:
        if item.active and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while active"]
        return []


@dataclass
class ChargebackMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: ChargebackMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackMilestoneRequiredTitleRule:
    message: str

    def check(self, item: ChargebackMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackMilestoneAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: ChargebackMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is out of range"]
        return []


@dataclass
class ChargebackMilestoneMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackMilestone) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackMilestoneRegionLengthRule:
    max_length: int

    def check(self, item: ChargebackMilestone) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackMilestoneValidator:
    """Runs every rule of a chargeback milestone."""

    rules: list[ChargebackMilestoneRule]

    def validate(self, item: ChargebackMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_milestone_validator() -> ChargebackMilestoneValidator:
    return ChargebackMilestoneValidator(
        rules=[ChargebackMilestoneActiveGuardRule(limit=255), ChargebackMilestoneTitleLengthRule(max_length=255), ChargebackMilestoneRequiredTitleRule(message="chargeback milestone needs an entry"), ChargebackMilestoneAllowedCategoryRule(allowed=[]), ChargebackMilestoneMinimumRangeRule(min=1.7, max=3152.0), ChargebackMilestoneRegionLengthRule(max_length=64)],
    )


class ChargebackMilestoneStep(Protocol):
    """One step of the chargeback milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackMilestone, value: float) -> float: ...


@dataclass
class PercentChargebackMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapChargebackMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryChargebackMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ChargebackMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackMilestoneEngine:
    """Runs the chargeback milestone steps in order and keeps a trace of each."""

    steps: list[ChargebackMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackMilestone) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ChargebackMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_milestone_engine() -> ChargebackMilestoneEngine:
    return ChargebackMilestoneEngine(
        steps=[PercentChargebackMilestoneAdjuster(percent=-3.0), CapChargebackMilestoneAdjuster(cap=26107.0), CategoryChargebackMilestoneAdjuster(factors={"north": 0.83, "central": 1.25, "online": 1.18})],
        trace=[],
        floor=0.6,
        ceiling=17558.5,
    )


@dataclass
class ChargebackMilestoneView:
    """How screens and exports show a chargeback milestone."""

    code: str
    title_text: str
    duration_minutes: str
    bytes_scanned: str
    category: str
    minimum: str
    attempts: str
    watermark: str
    maximum: str
    active: str
    region: str
    status_label: str


def to_chargeback_milestone_view(item: ChargebackMilestone) -> ChargebackMilestoneView:
    return ChargebackMilestoneView(
        code=item.code,
        title_text=item.title,
        duration_minutes=str(item.duration_minutes),
        bytes_scanned=str(item.bytes_scanned),
        category=truncate(item.category, 40),
        minimum=format(item.minimum, ".2f"),
        attempts=str(item.attempts),
        watermark=str(item.watermark),
        maximum=format(item.maximum, ".2f"),
        active=f"{item.active}",
        region=truncate(item.region, 40),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_milestone_views(items: list[ChargebackMilestone]) -> list[ChargebackMilestoneView]:
    views: list[ChargebackMilestoneView] = []
    for item in items:
        views.append(to_chargeback_milestone_view(item))
    return views


def sum_chargeback_milestone_view(view: ChargebackMilestoneView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_minimum = float(view.minimum)
    return float(parsed_duration_minutes) + float(parsed_bytes_scanned) + parsed_minimum


def chargeback_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def chargeback_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_chargeback_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
