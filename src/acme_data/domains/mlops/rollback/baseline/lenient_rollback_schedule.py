"""Lenient rollback schedules: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientRollbackScheduleStatus(StrEnum):
    """Where a lenient rollback schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRollbackSchedule:
    """A lenient rollback schedule as the rollback team keeps it."""

    code: str
    title: str
    archived: bool
    timezone: str
    schema_version: int
    pinned: bool
    window_days: int
    phone: str
    status: LenientRollbackScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRollbackScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRollbackScheduleStatus) -> bool:
        match self.status:
            case LenientRollbackScheduleStatus.PROPOSED:
                match next_:
                    case LenientRollbackScheduleStatus.APPROVED:
                        return True
                return False
            case LenientRollbackScheduleStatus.APPROVED:
                return next_ == LenientRollbackScheduleStatus.REJECTED or next_ == LenientRollbackScheduleStatus.WITHDRAWN
            case LenientRollbackScheduleStatus.REJECTED:
                return next_ == LenientRollbackScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientRollbackScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rollback schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(float(self.schema_version) - float(self.window_days), 2)

    def copy(self) -> LenientRollbackSchedule:
        return LenientRollbackSchedule(
            code=self.code,
            title=self.title,
            archived=self.archived,
            timezone=self.timezone,
            schema_version=self.schema_version,
            pinned=self.pinned,
            window_days=self.window_days,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_rollback_schedule(code: str, title: str) -> LenientRollbackSchedule:
    """Starts a lenient rollback schedule in status proposed."""
    return LenientRollbackSchedule(
        code=code,
        title=title,
        archived=False,
        timezone="",
        schema_version=0,
        pinned=False,
        window_days=0,
        phone="",
        status=LenientRollbackScheduleStatus.PROPOSED,
    )


class LenientRollbackScheduleRule(Protocol):
    """A rule a lenient rollback schedule must pass. Check returns its problems, or none."""

    def check(self, item: LenientRollbackSchedule) -> list[str]: ...


@dataclass
class LenientRollbackScheduleArchivedGuardRule:
    limit: int

    def check(self, item: LenientRollbackSchedule) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class LenientRollbackScheduleCodeLengthRule:
    max_length: int

    def check(self, item: LenientRollbackSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackScheduleRequiredTitleRule:
    message: str

    def check(self, item: LenientRollbackSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRollbackScheduleTitleLengthRule:
    max_length: int

    def check(self, item: LenientRollbackSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackScheduleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientRollbackSchedule) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackScheduleValidator:
    """Runs every rule of a lenient rollback schedule."""

    rules: list[LenientRollbackScheduleRule]

    def validate(self, item: LenientRollbackSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRollbackSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRollbackSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rollback_schedule_validator() -> LenientRollbackScheduleValidator:
    return LenientRollbackScheduleValidator(
        rules=[LenientRollbackScheduleArchivedGuardRule(limit=3600), LenientRollbackScheduleCodeLengthRule(max_length=32), LenientRollbackScheduleRequiredTitleRule(message="lenient rollback schedule needs a value"), LenientRollbackScheduleTitleLengthRule(max_length=32), LenientRollbackScheduleWindowDaysRangeRule(min=80, max=120)],
    )


@dataclass
class LenientRollbackScheduleView:
    """How screens and exports show a lenient rollback schedule."""

    code: str
    title: str
    archived: str
    timezone_text: str
    schema_version_text: str
    pinned_text: str
    window_days: str
    phone_text: str
    status_label: str


def to_lenient_rollback_schedule_view(item: LenientRollbackSchedule) -> LenientRollbackScheduleView:
    return LenientRollbackScheduleView(
        code=truncate(item.code, 80),
        title=item.title,
        archived=f"{item.archived}",
        timezone_text=item.timezone,
        schema_version_text=str(item.schema_version),
        pinned_text=f"{item.pinned}",
        window_days=str(item.window_days),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rollback_schedule_views(items: list[LenientRollbackSchedule]) -> list[LenientRollbackScheduleView]:
    views: list[LenientRollbackScheduleView] = []
    for item in items:
        views.append(to_lenient_rollback_schedule_view(item))
    return views


def sum_lenient_rollback_schedule_view(view: LenientRollbackScheduleView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_schema_version) + float(parsed_window_days)


@dataclass
class LenientRollbackScheduleReport:
    """Totals of lenient rollback schedules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_rollback_schedule_report(
    title: str,
    items: list[LenientRollbackSchedule],
    clock: Clock,
) -> LenientRollbackScheduleReport:
    groups: dict[str, list[LenientRollbackSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRollbackSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return LenientRollbackScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_rollback_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_lenient_rollback_schedule_code(code: str) -> str:
    """Puts a lenient rollback schedule code in its canonical LRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRS-"):
        return clean
    return f"LRS-{clean.replace(' ', '-')}"


def lenient_rollback_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
