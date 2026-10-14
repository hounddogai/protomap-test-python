"""Primary export schedules: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_entry.legacy_parameter_exception import (
    normalize_legacy_parameter_exception_code,
)
from acme_data.domains.notebooks.parameter.parameter_entry.weighted_parameter_entry import WeightedParameterEntry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryExportScheduleStatus(StrEnum):
    """Where a primary export schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryExportSchedule:
    """The record of a primary export schedule and its current status."""

    code: str
    label: str
    retries: int
    rate: float
    category: str
    archived: bool
    schema_version: int
    drift: float
    threshold: float
    status: PrimaryExportScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExportScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExportScheduleStatus) -> bool:
        match self.status:
            case PrimaryExportScheduleStatus.DRAFT:
                return next_ == PrimaryExportScheduleStatus.SUSPENDED or next_ == PrimaryExportScheduleStatus.CLOSED
            case PrimaryExportScheduleStatus.PENDING:
                return next_ == PrimaryExportScheduleStatus.CLOSED
            case PrimaryExportScheduleStatus.ACTIVE:
                match next_:
                    case PrimaryExportScheduleStatus.SUSPENDED | PrimaryExportScheduleStatus.CLOSED:
                        return True
                return False
            case PrimaryExportScheduleStatus.SUSPENDED:
                return next_ == PrimaryExportScheduleStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryExportScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary export schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) * float(self.schema_version), 2)

    def copy(self) -> PrimaryExportSchedule:
        return PrimaryExportSchedule(
            code=self.code,
            label=self.label,
            retries=self.retries,
            rate=self.rate,
            category=self.category,
            archived=self.archived,
            schema_version=self.schema_version,
            drift=self.drift,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_export_schedule(code: str, label: str) -> PrimaryExportSchedule:
    """Starts a primary export schedule in status draft."""
    return PrimaryExportSchedule(
        code=code,
        label=label,
        retries=0,
        rate=0.0,
        category="",
        archived=False,
        schema_version=0,
        drift=0.0,
        threshold=0.0,
        status=PrimaryExportScheduleStatus.DRAFT,
    )


class PrimaryExportScheduleRule(Protocol):
    """A rule a primary export schedule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExportSchedule) -> list[str]: ...


@dataclass
class PrimaryExportScheduleLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryExportSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportScheduleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryExportSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class PrimaryExportScheduleCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryExportSchedule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportScheduleRequiredCodeRule:
    message: str

    def check(self, item: PrimaryExportSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExportScheduleDriftRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryExportSchedule) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryExportScheduleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryExportSchedule) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryExportScheduleValidator:
    """Runs every rule of a primary export schedule."""

    rules: list[PrimaryExportScheduleRule]

    def validate(self, item: PrimaryExportSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExportSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExportSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_export_schedule_validator() -> PrimaryExportScheduleValidator:
    return PrimaryExportScheduleValidator(
        rules=[PrimaryExportScheduleLabelLengthRule(max_length=1000), PrimaryExportScheduleAllowedLabelRule(allowed=["lenient"]), PrimaryExportScheduleCategoryLengthRule(max_length=16), PrimaryExportScheduleRequiredCodeRule(message="primary export schedule needs an entry"), PrimaryExportScheduleDriftRangeRule(min=9.5, max=3721.1), PrimaryExportScheduleSchemaVersionRangeRule(min=80, max=255)],
    )


@dataclass
class PrimaryExportScheduleView:
    """How screens and exports show a primary export schedule."""

    code_text: str
    label: str
    retries: str
    rate: str
    category: str
    archived: str
    schema_version: str
    drift_text: str
    threshold: str
    status_label: str


def to_primary_export_schedule_view(item: PrimaryExportSchedule) -> PrimaryExportScheduleView:
    return PrimaryExportScheduleView(
        code_text=item.code,
        label=item.label,
        retries=str(item.retries),
        rate=format(item.rate, ".2f"),
        category=truncate(item.category, 40),
        archived=f"{item.archived}",
        schema_version=str(item.schema_version),
        drift_text=format(item.drift, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_export_schedule_views(items: list[PrimaryExportSchedule]) -> list[PrimaryExportScheduleView]:
    views: list[PrimaryExportScheduleView] = []
    for item in items:
        views.append(to_primary_export_schedule_view(item))
    return views


def sum_primary_export_schedule_view(view: PrimaryExportScheduleView) -> float:
    parsed_retries = int(view.retries)
    parsed_rate = float(view.rate)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_retries) + parsed_rate + float(parsed_schema_version)


def classify_primary_export_schedule(score: float) -> str:
    """Names the band a primary export schedule score falls in."""
    if score < 19.5:
        return "medium"
    if score < 95.9:
        return "high"
    return "watch"


def probe_primary_export_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-export-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_parameter_entries_for_schedule(items: list[WeightedParameterEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_primary_export_schedules_from_entry(items: list[WeightedParameterEntry]) -> list[PrimaryExportSchedule]:
    out: list[PrimaryExportSchedule] = []
    for item in items:
        derived = new_primary_export_schedule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_primary_export_schedule(item: PrimaryExportSchedule) -> str:
    return normalize_legacy_parameter_exception_code(item.code)
