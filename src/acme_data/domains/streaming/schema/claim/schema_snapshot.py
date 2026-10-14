"""Schema snapshots: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class SchemaSnapshotStatus(StrEnum):
    """Where a schema snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchemaSnapshot:
    """A schema snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    cost: float
    owner_team: str
    timezone: str
    updated_at: int
    channel: str
    sample_rate: float
    batch_size: int
    rate: float
    region: str
    status: SchemaSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaSnapshotStatus) -> bool:
        match self.status:
            case SchemaSnapshotStatus.CREATED:
                return next_ == SchemaSnapshotStatus.VALIDATED
            case SchemaSnapshotStatus.VALIDATED:
                match next_:
                    case SchemaSnapshotStatus.PUBLISHED | SchemaSnapshotStatus.RETIRED:
                        return True
                return False
            case SchemaSnapshotStatus.PUBLISHED:
                return next_ == SchemaSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: SchemaSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.rate * float(self.batch_size), 2)

    def copy(self) -> SchemaSnapshot:
        return SchemaSnapshot(
            code=self.code,
            title=self.title,
            cost=self.cost,
            owner_team=self.owner_team,
            timezone=self.timezone,
            updated_at=self.updated_at,
            channel=self.channel,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            rate=self.rate,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_schema_snapshot(code: str, title: str) -> SchemaSnapshot:
    """Starts a schema snapshot in status created."""
    return SchemaSnapshot(
        code=code,
        title=title,
        cost=0.0,
        owner_team="",
        timezone="",
        updated_at=0,
        channel="",
        sample_rate=0.0,
        batch_size=0,
        rate=0.0,
        region="",
        status=SchemaSnapshotStatus.CREATED,
    )


class SchemaSnapshotRule(Protocol):
    """A rule a schema snapshot must pass. Check returns its problems, or none."""

    def check(self, item: SchemaSnapshot) -> list[str]: ...


@dataclass
class SchemaSnapshotCostRangeRule:
    min: float
    max: float

    def check(self, item: SchemaSnapshot) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaSnapshotTimezoneLengthRule:
    max_length: int

    def check(self, item: SchemaSnapshot) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaSnapshotRequiredTitleRule:
    message: str

    def check(self, item: SchemaSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: SchemaSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: SchemaSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaSnapshotRequiredCodeRule:
    message: str

    def check(self, item: SchemaSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaSnapshotValidator:
    """Runs every rule of a schema snapshot."""

    rules: list[SchemaSnapshotRule]

    def validate(self, item: SchemaSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_snapshot_validator() -> SchemaSnapshotValidator:
    return SchemaSnapshotValidator(
        rules=[SchemaSnapshotCostRangeRule(min=3.4, max=1136.6), SchemaSnapshotTimezoneLengthRule(max_length=16), SchemaSnapshotRequiredTitleRule(message="schema snapshot needs a value"), SchemaSnapshotTitleLengthRule(max_length=64), SchemaSnapshotCodeLengthRule(max_length=80), SchemaSnapshotRequiredCodeRule(message="schema snapshot needs an entry")],
    )


@dataclass
class SchemaSnapshotView:
    """How screens and exports show a schema snapshot."""

    code_text: str
    title: str
    cost_text: str
    owner_team_text: str
    timezone_text: str
    updated_at: str
    channel: str
    sample_rate: str
    batch_size_text: str
    rate_text: str
    region: str
    status_label: str


def to_schema_snapshot_view(item: SchemaSnapshot) -> SchemaSnapshotView:
    return SchemaSnapshotView(
        code_text=item.code,
        title=truncate(item.title, 120),
        cost_text=format(item.cost, ".2f"),
        owner_team_text=item.owner_team,
        timezone_text=item.timezone,
        updated_at=str(item.updated_at),
        channel=truncate(item.channel, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        batch_size_text=str(item.batch_size),
        rate_text=format(item.rate, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_schema_snapshot_views(items: list[SchemaSnapshot]) -> list[SchemaSnapshotView]:
    views: list[SchemaSnapshotView] = []
    for item in items:
        views.append(to_schema_snapshot_view(item))
    return views


def sum_schema_snapshot_view(view: SchemaSnapshotView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_cost + float(parsed_updated_at) + parsed_sample_rate


def schema_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schema_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
