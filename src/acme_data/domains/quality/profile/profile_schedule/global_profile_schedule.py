"""Global profile schedules: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalProfileScheduleStatus(StrEnum):
    """Where a global profile schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalProfileSchedule:
    """A global profile schedule. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    pinned: bool
    revision: int
    ceiling: float
    status: GlobalProfileScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalProfileScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalProfileScheduleStatus) -> bool:
        match self.status:
            case GlobalProfileScheduleStatus.PLANNED:
                match next_:
                    case GlobalProfileScheduleStatus.COMPLETED:
                        return True
                return False
            case GlobalProfileScheduleStatus.SCHEDULED:
                match next_:
                    case GlobalProfileScheduleStatus.CANCELLED:
                        return True
                return False
            case GlobalProfileScheduleStatus.IN_PROGRESS:
                return next_ == GlobalProfileScheduleStatus.COMPLETED or next_ == GlobalProfileScheduleStatus.CANCELLED
            case GlobalProfileScheduleStatus.COMPLETED:
                match next_:
                    case GlobalProfileScheduleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalProfileScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global profile schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) - float(self.bytes_scanned), 2)

    def copy(self) -> GlobalProfileSchedule:
        return GlobalProfileSchedule(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            pinned=self.pinned,
            revision=self.revision,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_profile_schedule(code: str, label: str) -> GlobalProfileSchedule:
    """Starts a global profile schedule in status planned."""
    return GlobalProfileSchedule(
        code=code,
        label=label,
        bytes_scanned=0,
        pinned=False,
        revision=0,
        ceiling=0.0,
        status=GlobalProfileScheduleStatus.PLANNED,
    )


class GlobalProfileScheduleRule(Protocol):
    """A rule a global profile schedule must pass. Check returns its problems, or none."""

    def check(self, item: GlobalProfileSchedule) -> list[str]: ...


@dataclass
class GlobalProfileScheduleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalProfileSchedule) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalProfileScheduleLabelLengthRule:
    max_length: int

    def check(self, item: GlobalProfileSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalProfileSchedulePinnedGuardRule:
    limit: int

    def check(self, item: GlobalProfileSchedule) -> list[str]:
        if item.pinned and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while pinned"]
        return []


@dataclass
class GlobalProfileScheduleRequiredLabelRule:
    message: str

    def check(self, item: GlobalProfileSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalProfileScheduleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: GlobalProfileSchedule) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class GlobalProfileScheduleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalProfileSchedule) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalProfileScheduleValidator:
    """Runs every rule of a global profile schedule."""

    rules: list[GlobalProfileScheduleRule]

    def validate(self, item: GlobalProfileSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalProfileSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalProfileSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_profile_schedule_validator() -> GlobalProfileScheduleValidator:
    return GlobalProfileScheduleValidator(
        rules=[GlobalProfileScheduleCeilingRangeRule(min=4.9, max=4919.0), GlobalProfileScheduleLabelLengthRule(max_length=1000), GlobalProfileSchedulePinnedGuardRule(limit=64), GlobalProfileScheduleRequiredLabelRule(message="global profile schedule needs this field"), GlobalProfileScheduleBytesScannedRangeRule(min=64, max=86400), GlobalProfileScheduleRevisionRangeRule(min=16, max=120)],
    )


@dataclass
class GlobalProfileScheduleReport:
    """Totals of global profile schedules by label."""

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


def build_global_profile_schedule_report(
    title: str,
    items: list[GlobalProfileSchedule],
    clock: Clock,
) -> GlobalProfileScheduleReport:
    groups: dict[str, list[GlobalProfileSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalProfileSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return GlobalProfileScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_profile_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_global_profile_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-profile-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_profile_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
