"""Retention profiles: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionProfileStatus(StrEnum):
    """Where a retention profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RetentionProfile:
    """A retention profile as the retention team keeps it."""

    code: str
    label: str
    null_ratio: float
    duration_minutes: int
    discount: float
    owner_id: str
    tags: list[str]
    phone: str
    status: RetentionProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RetentionProfileStatus) -> bool:
        match self.status:
            case RetentionProfileStatus.PLANNED:
                match next_:
                    case RetentionProfileStatus.SCHEDULED | RetentionProfileStatus.CANCELLED:
                        return True
                return False
            case RetentionProfileStatus.SCHEDULED:
                match next_:
                    case RetentionProfileStatus.IN_PROGRESS:
                        return True
                return False
            case RetentionProfileStatus.IN_PROGRESS:
                match next_:
                    case RetentionProfileStatus.COMPLETED:
                        return True
                return False
            case RetentionProfileStatus.COMPLETED:
                match next_:
                    case RetentionProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) - self.discount, 2)

    def copy(self) -> RetentionProfile:
        return RetentionProfile(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            duration_minutes=self.duration_minutes,
            discount=self.discount,
            owner_id=self.owner_id,
            tags=self.tags,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_retention_profile(code: str, label: str) -> RetentionProfile:
    """Starts a retention profile in status planned."""
    return RetentionProfile(
        code=code,
        label=label,
        null_ratio=0.0,
        duration_minutes=0,
        discount=0.0,
        owner_id="",
        tags=[],
        phone="",
        status=RetentionProfileStatus.PLANNED,
    )


class RetentionProfileRule(Protocol):
    """A rule a retention profile must pass. Check returns its problems, or none."""

    def check(self, item: RetentionProfile) -> list[str]: ...


@dataclass
class RetentionProfileRequiredLabelRule:
    message: str

    def check(self, item: RetentionProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionProfileRequiredOwnerIdRule:
    message: str

    def check(self, item: RetentionProfile) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionProfileLabelLengthRule:
    max_length: int

    def check(self, item: RetentionProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionProfileDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RetentionProfile) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionProfileOwnerIdLengthRule:
    max_length: int

    def check(self, item: RetentionProfile) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionProfileValidator:
    """Runs every rule of a retention profile."""

    rules: list[RetentionProfileRule]

    def validate(self, item: RetentionProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_profile_validator() -> RetentionProfileValidator:
    return RetentionProfileValidator(
        rules=[RetentionProfileRequiredLabelRule(message="retention profile needs this field"), RetentionProfileRequiredOwnerIdRule(message="retention profile needs an entry"), RetentionProfileLabelLengthRule(max_length=1000), RetentionProfileDurationMinutesRangeRule(min=80, max=120), RetentionProfileOwnerIdLengthRule(max_length=3600)],
    )


@dataclass
class RetentionProfileReport:
    """Totals of retention profiles by label."""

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


def build_retention_profile_report(
    title: str,
    items: list[RetentionProfile],
    clock: Clock,
) -> RetentionProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return RetentionProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_retention_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
