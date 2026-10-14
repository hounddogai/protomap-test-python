"""Scheduled access request manifests: the record, its validation rules, reports, and policies."""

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


class ScheduledAccessRequestManifestStatus(StrEnum):
    """Where a scheduled access request manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledAccessRequestManifest:
    """The record of a scheduled access request manifest and its current status."""

    code: str
    name: str
    contact_email: str
    maximum: float
    budget: float
    notes: str
    floor_value: float
    currency: str
    created_at: int
    column: str
    visible: bool
    status: ScheduledAccessRequestManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAccessRequestManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAccessRequestManifestStatus) -> bool:
        match self.status:
            case ScheduledAccessRequestManifestStatus.PLANNED:
                match next_:
                    case ScheduledAccessRequestManifestStatus.SCHEDULED | ScheduledAccessRequestManifestStatus.IN_PROGRESS:
                        return True
                return False
            case ScheduledAccessRequestManifestStatus.SCHEDULED:
                return next_ == ScheduledAccessRequestManifestStatus.COMPLETED or next_ == ScheduledAccessRequestManifestStatus.CANCELLED
            case ScheduledAccessRequestManifestStatus.IN_PROGRESS:
                match next_:
                    case ScheduledAccessRequestManifestStatus.CANCELLED:
                        return True
                return False
            case ScheduledAccessRequestManifestStatus.COMPLETED:
                match next_:
                    case ScheduledAccessRequestManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledAccessRequestManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled access request manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled access request manifest'} {self.code}"

    def net_value(self) -> float:
        return round(self.floor_value + self.budget, 2)

    def copy(self) -> ScheduledAccessRequestManifest:
        return ScheduledAccessRequestManifest(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            maximum=self.maximum,
            budget=self.budget,
            notes=self.notes,
            floor_value=self.floor_value,
            currency=self.currency,
            created_at=self.created_at,
            column=self.column,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_access_request_manifest(code: str, name: str) -> ScheduledAccessRequestManifest:
    """Starts a scheduled access request manifest in status planned."""
    return ScheduledAccessRequestManifest(
        code=code,
        name=name,
        contact_email="",
        maximum=0.0,
        budget=0.0,
        notes="",
        floor_value=0.0,
        currency="",
        created_at=0,
        column="",
        visible=False,
        status=ScheduledAccessRequestManifestStatus.PLANNED,
    )


class ScheduledAccessRequestManifestRule(Protocol):
    """A rule a scheduled access request manifest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAccessRequestManifest) -> list[str]: ...


@dataclass
class ScheduledAccessRequestManifestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledAccessRequestManifest) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ScheduledAccessRequestManifestContactEmailLengthRule:
    max_length: int

    def check(self, item: ScheduledAccessRequestManifest) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAccessRequestManifestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledAccessRequestManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAccessRequestManifestValidator:
    """Runs every rule of a scheduled access request manifest."""

    rules: list[ScheduledAccessRequestManifestRule]

    def validate(self, item: ScheduledAccessRequestManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledAccessRequestManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAccessRequestManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_access_request_manifest_validator() -> ScheduledAccessRequestManifestValidator:
    return ScheduledAccessRequestManifestValidator(
        rules=[ScheduledAccessRequestManifestFloorValueRangeRule(min=0.8, max=3855.1), ScheduledAccessRequestManifestContactEmailLengthRule(max_length=32), ScheduledAccessRequestManifestCodeLengthRule(max_length=255)],
    )


@dataclass
class ScheduledAccessRequestManifestReport:
    """Totals of scheduled access request manifests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_scheduled_access_request_manifest_report(
    title: str,
    items: list[ScheduledAccessRequestManifest],
    clock: Clock,
) -> ScheduledAccessRequestManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledAccessRequestManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_access_request_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def scheduled_access_request_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41993.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41993.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_access_request_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_access_request_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
