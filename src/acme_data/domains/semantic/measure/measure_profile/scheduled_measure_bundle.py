"""Scheduled measure bundles: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledMeasureBundleStatus(StrEnum):
    """Where a scheduled measure bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledMeasureBundle:
    """One scheduled measure bundle, with what the planners need to act on it."""

    code: str
    name: str
    reviewer: str
    created_at: int
    archived: bool
    label: str
    attributes: dict[str, str]
    status: ScheduledMeasureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMeasureBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMeasureBundleStatus) -> bool:
        match self.status:
            case ScheduledMeasureBundleStatus.CREATED:
                match next_:
                    case ScheduledMeasureBundleStatus.PUBLISHED | ScheduledMeasureBundleStatus.RETIRED:
                        return True
                return False
            case ScheduledMeasureBundleStatus.VALIDATED:
                match next_:
                    case ScheduledMeasureBundleStatus.PUBLISHED | ScheduledMeasureBundleStatus.RETIRED:
                        return True
                return False
            case ScheduledMeasureBundleStatus.PUBLISHED:
                match next_:
                    case ScheduledMeasureBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMeasureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled measure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> ScheduledMeasureBundle:
        return ScheduledMeasureBundle(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            created_at=self.created_at,
            archived=self.archived,
            label=self.label,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_measure_bundle(code: str, name: str) -> ScheduledMeasureBundle:
    """Starts a scheduled measure bundle in status created."""
    return ScheduledMeasureBundle(
        code=code,
        name=name,
        reviewer="",
        created_at=0,
        archived=False,
        label="",
        attributes={},
        status=ScheduledMeasureBundleStatus.CREATED,
    )


class ScheduledMeasureBundleRule(Protocol):
    """A rule a scheduled measure bundle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMeasureBundle) -> list[str]: ...


@dataclass
class ScheduledMeasureBundleCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureBundleLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureBundleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMeasureBundle) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMeasureBundleReviewerLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureBundle) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureBundleValidator:
    """Runs every rule of a scheduled measure bundle."""

    rules: list[ScheduledMeasureBundleRule]

    def validate(self, item: ScheduledMeasureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMeasureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMeasureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_measure_bundle_validator() -> ScheduledMeasureBundleValidator:
    return ScheduledMeasureBundleValidator(
        rules=[ScheduledMeasureBundleCodeLengthRule(max_length=80), ScheduledMeasureBundleLabelLengthRule(max_length=64), ScheduledMeasureBundleCreatedAtRangeRule(min=255, max=86400), ScheduledMeasureBundleReviewerLengthRule(max_length=1000)],
    )


@dataclass
class ScheduledMeasureBundleReport:
    """Totals of scheduled measure bundles by name."""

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


def build_scheduled_measure_bundle_report(
    title: str,
    items: list[ScheduledMeasureBundle],
    clock: Clock,
) -> ScheduledMeasureBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledMeasureBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_measure_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_scheduled_measure_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-measure-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
