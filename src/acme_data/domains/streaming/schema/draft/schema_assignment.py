"""Schema assignments: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_plan import (
    ConsumerLagPlan,
    classify_consumer_lag_plan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaAssignmentStatus(StrEnum):
    """Where a schema assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SchemaAssignment:
    """The record of a schema assignment and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    phone: str
    rate: float
    minimum: float
    duration_minutes: int
    title: str
    ceiling: float
    checksum: str
    status: SchemaAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SchemaAssignmentStatus) -> bool:
        match self.status:
            case SchemaAssignmentStatus.PLANNED:
                match next_:
                    case SchemaAssignmentStatus.SCHEDULED:
                        return True
                return False
            case SchemaAssignmentStatus.SCHEDULED:
                match next_:
                    case SchemaAssignmentStatus.COMPLETED | SchemaAssignmentStatus.CANCELLED:
                        return True
                return False
            case SchemaAssignmentStatus.IN_PROGRESS:
                match next_:
                    case SchemaAssignmentStatus.CANCELLED:
                        return True
                return False
            case SchemaAssignmentStatus.COMPLETED:
                match next_:
                    case SchemaAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema assignment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(self.minimum + self.ceiling, 2)

    def copy(self) -> SchemaAssignment:
        return SchemaAssignment(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            phone=self.phone,
            rate=self.rate,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            title=self.title,
            ceiling=self.ceiling,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_assignment(code: str, name: str) -> SchemaAssignment:
    """Starts a schema assignment in status planned."""
    return SchemaAssignment(
        code=code,
        name=name,
        attributes={},
        phone="",
        rate=0.0,
        minimum=0.0,
        duration_minutes=0,
        title="",
        ceiling=0.0,
        checksum="",
        status=SchemaAssignmentStatus.PLANNED,
    )


class SchemaAssignmentRule(Protocol):
    """A rule a schema assignment must pass. Check returns its problems, or none."""

    def check(self, item: SchemaAssignment) -> list[str]: ...


@dataclass
class SchemaAssignmentRateRangeRule:
    min: float
    max: float

    def check(self, item: SchemaAssignment) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaAssignmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SchemaAssignment) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: SchemaAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaAssignmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: SchemaAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class SchemaAssignmentMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SchemaAssignment) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class SchemaAssignmentValidator:
    """Runs every rule of a schema assignment."""

    rules: list[SchemaAssignmentRule]

    def validate(self, item: SchemaAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_assignment_validator() -> SchemaAssignmentValidator:
    return SchemaAssignmentValidator(
        rules=[SchemaAssignmentRateRangeRule(min=7.0, max=1992.1), SchemaAssignmentCeilingRangeRule(min=0.7, max=2937.5), SchemaAssignmentCodePrefixRule(prefix="OPS"), SchemaAssignmentAllowedNameRule(allowed=[]), SchemaAssignmentMinimumRangeRule(min=5.0, max=1619.5)],
    )


@dataclass
class SchemaAssignmentView:
    """How screens and exports show a schema assignment."""

    code: str
    name_text: str
    phone: str
    rate: str
    minimum: str
    duration_minutes_text: str
    title: str
    ceiling: str
    checksum: str
    status_label: str


def to_schema_assignment_view(item: SchemaAssignment) -> SchemaAssignmentView:
    return SchemaAssignmentView(
        code=item.code,
        name_text=item.name,
        phone=item.phone,
        rate=format(item.rate, ".2f"),
        minimum=format(item.minimum, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        title=truncate(item.title, 64),
        ceiling=format(item.ceiling, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_schema_assignment_views(items: list[SchemaAssignment]) -> list[SchemaAssignmentView]:
    views: list[SchemaAssignmentView] = []
    for item in items:
        views.append(to_schema_assignment_view(item))
    return views


def sum_schema_assignment_view(view: SchemaAssignmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_minimum = float(view.minimum)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_rate + parsed_minimum + float(parsed_duration_minutes)


@dataclass
class SchemaAssignmentReport:
    """Totals of schema assignments by name."""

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


def build_schema_assignment_report(
    title: str,
    items: list[SchemaAssignment],
    clock: Clock,
) -> SchemaAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return SchemaAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schema_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schema_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def schema_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_schema_assignment(score: float) -> str:
    """Names the band a schema assignment score falls in."""
    if score < 13.1:
        return "watch"
    if score < 77.6:
        return "critical"
    return "medium"


def summarize_consumer_lag_plans_for_assignment(items: list[ConsumerLagPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_schema_assignments_from_plan(items: list[ConsumerLagPlan]) -> list[SchemaAssignment]:
    out: list[SchemaAssignment] = []
    for item in items:
        derived = new_schema_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_schema_assignment(item: SchemaAssignment) -> str:
    return classify_consumer_lag_plan(item.net_volume())
