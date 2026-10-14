"""Schedule entries: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduleEntryStatus(StrEnum):
    """Where a schedule entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduleEntry:
    """One schedule entry, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    partition: str
    freshness_hours: int
    status: ScheduleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleEntryStatus) -> bool:
        match self.status:
            case ScheduleEntryStatus.REQUESTED:
                return next_ == ScheduleEntryStatus.GRANTED or next_ == ScheduleEntryStatus.REVOKED
            case ScheduleEntryStatus.GRANTED:
                return next_ == ScheduleEntryStatus.REVOKED or next_ == ScheduleEntryStatus.EXPIRED
            case ScheduleEntryStatus.REVOKED:
                match next_:
                    case ScheduleEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> ScheduleEntry:
        return ScheduleEntry(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            partition=self.partition,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schedule_entry(code: str, name: str) -> ScheduleEntry:
    """Starts a schedule entry in status requested."""
    return ScheduleEntry(
        code=code,
        name=name,
        dataset_id="",
        partition="",
        freshness_hours=0,
        status=ScheduleEntryStatus.REQUESTED,
    )


class ScheduleEntryRule(Protocol):
    """A rule a schedule entry must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleEntry) -> list[str]: ...


@dataclass
class ScheduleEntryDatasetIdLengthRule:
    max_length: int

    def check(self, item: ScheduleEntry) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleEntryCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleEntryAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: ScheduleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is missing"]
        return []


@dataclass
class ScheduleEntryCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleEntryRequiredCodeRule:
    message: str

    def check(self, item: ScheduleEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleEntryRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduleEntry) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleEntryValidator:
    """Runs every rule of a schedule entry."""

    rules: list[ScheduleEntryRule]

    def validate(self, item: ScheduleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_entry_validator() -> ScheduleEntryValidator:
    return ScheduleEntryValidator(
        rules=[ScheduleEntryDatasetIdLengthRule(max_length=255), ScheduleEntryCodeLengthRule(max_length=1000), ScheduleEntryAllowedDatasetIdRule(allowed=["primary"]), ScheduleEntryCodePrefixRule(prefix="OPS"), ScheduleEntryRequiredCodeRule(message="schedule entry needs this field"), ScheduleEntryRequiredDatasetIdRule(message="schedule entry needs an entry")],
    )


@dataclass
class ScheduleEntryView:
    """How screens and exports show a schedule entry."""

    code_text: str
    name_text: str
    dataset_id: str
    partition: str
    freshness_hours: str
    status_label: str


def to_schedule_entry_view(item: ScheduleEntry) -> ScheduleEntryView:
    return ScheduleEntryView(
        code_text=item.code,
        name_text=item.name,
        dataset_id=item.dataset_id,
        partition=truncate(item.partition, 64),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_entry_views(items: list[ScheduleEntry]) -> list[ScheduleEntryView]:
    views: list[ScheduleEntryView] = []
    for item in items:
        views.append(to_schedule_entry_view(item))
    return views


def sum_schedule_entry_view(view: ScheduleEntryView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


def schedule_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_schedule_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
