"""Incident schedules: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.mapping.quarantine_preference import (
    QuarantinePreference,
    quarantine_preference_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentScheduleStatus(StrEnum):
    """Where a incident schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IncidentSchedule:
    """A incident schedule. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    visible: bool
    threshold: float
    ceiling: float
    dataset_id: str
    expires_at: int
    margin: float
    name: str
    column: str
    status: IncidentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IncidentScheduleStatus) -> bool:
        match self.status:
            case IncidentScheduleStatus.NEW:
                return next_ == IncidentScheduleStatus.QUEUED or next_ == IncidentScheduleStatus.DONE
            case IncidentScheduleStatus.QUEUED:
                return next_ == IncidentScheduleStatus.RUNNING or next_ == IncidentScheduleStatus.FAILED
            case IncidentScheduleStatus.RUNNING:
                match next_:
                    case IncidentScheduleStatus.FAILED:
                        return True
                return False
            case IncidentScheduleStatus.DONE:
                return next_ == IncidentScheduleStatus.FAILED
        return False

    def move_to(self, next_: IncidentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'incident schedule'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.version) + self.margin, 2)

    def copy(self) -> IncidentSchedule:
        return IncidentSchedule(
            code=self.code,
            label=self.label,
            version=self.version,
            visible=self.visible,
            threshold=self.threshold,
            ceiling=self.ceiling,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            margin=self.margin,
            name=self.name,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_schedule(code: str, label: str) -> IncidentSchedule:
    """Starts a incident schedule in status new."""
    return IncidentSchedule(
        code=code,
        label=label,
        version=0,
        visible=False,
        threshold=0.0,
        ceiling=0.0,
        dataset_id="",
        expires_at=0,
        margin=0.0,
        name="",
        column="",
        status=IncidentScheduleStatus.NEW,
    )


class IncidentScheduleRule(Protocol):
    """A rule a incident schedule must pass. Check returns its problems, or none."""

    def check(self, item: IncidentSchedule) -> list[str]: ...


@dataclass
class IncidentScheduleNameLengthRule:
    max_length: int

    def check(self, item: IncidentSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentScheduleCodeLengthRule:
    max_length: int

    def check(self, item: IncidentSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentScheduleRequiredDatasetIdRule:
    message: str

    def check(self, item: IncidentSchedule) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentScheduleRequiredCodeRule:
    message: str

    def check(self, item: IncidentSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentScheduleValidator:
    """Runs every rule of a incident schedule."""

    rules: list[IncidentScheduleRule]

    def validate(self, item: IncidentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_schedule_validator() -> IncidentScheduleValidator:
    return IncidentScheduleValidator(
        rules=[IncidentScheduleNameLengthRule(max_length=16), IncidentScheduleCodeLengthRule(max_length=86400), IncidentScheduleRequiredDatasetIdRule(message="incident schedule needs an entry"), IncidentScheduleRequiredCodeRule(message="incident schedule needs this field")],
    )


@dataclass
class IncidentScheduleView:
    """How screens and exports show a incident schedule."""

    code: str
    label_text: str
    version_text: str
    visible_text: str
    threshold: str
    ceiling: str
    dataset_id: str
    expires_at: str
    margin_text: str
    name: str
    column: str
    status_label: str


def to_incident_schedule_view(item: IncidentSchedule) -> IncidentScheduleView:
    return IncidentScheduleView(
        code=item.code,
        label_text=item.label,
        version_text=str(item.version),
        visible_text=f"{item.visible}",
        threshold=format(item.threshold, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        dataset_id=truncate(item.dataset_id, 120),
        expires_at=str(item.expires_at),
        margin_text=format(item.margin, ".2f"),
        name=item.name,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_incident_schedule_views(items: list[IncidentSchedule]) -> list[IncidentScheduleView]:
    views: list[IncidentScheduleView] = []
    for item in items:
        views.append(to_incident_schedule_view(item))
    return views


def sum_incident_schedule_view(view: IncidentScheduleView) -> float:
    parsed_version = int(view.version_text)
    parsed_threshold = float(view.threshold)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_version) + parsed_threshold + parsed_ceiling


@dataclass
class IncidentScheduleReport:
    """Totals of incident schedules by label."""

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


def build_incident_schedule_report(
    title: str,
    items: list[IncidentSchedule],
    clock: Clock,
) -> IncidentScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return IncidentScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_incident_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_incident_schedule_code(code: str) -> str:
    """Puts a incident schedule code in its canonical IS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IS-"):
        return clean
    return f"IS-{clean.replace(' ', '-')}"


def classify_incident_schedule(score: float) -> str:
    """Names the band a incident schedule score falls in."""
    if score < 51.6:
        return "low"
    if score < 86.5:
        return "elevated"
    return "critical"


def incident_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11857.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11857.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_quarantine_preferences_for_schedule(items: list[QuarantinePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_incident_schedules_from_preference(items: list[QuarantinePreference]) -> list[IncidentSchedule]:
    out: list[IncidentSchedule] = []
    for item in items:
        derived = new_incident_schedule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_incident_schedule(item: IncidentSchedule) -> str:
    return quarantine_preference_bucket(item.net_exposure())
