"""Fallback schedule entries: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackScheduleEntryStatus(StrEnum):
    """Where a fallback schedule entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackScheduleEntry:
    """A fallback schedule entry. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    weight: float
    schema_version: int
    pinned: bool
    status: FallbackScheduleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackScheduleEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackScheduleEntryStatus) -> bool:
        match self.status:
            case FallbackScheduleEntryStatus.OPEN:
                return next_ == FallbackScheduleEntryStatus.IN_REVIEW
            case FallbackScheduleEntryStatus.IN_REVIEW:
                match next_:
                    case FallbackScheduleEntryStatus.ARCHIVED:
                        return True
                return False
            case FallbackScheduleEntryStatus.RESOLVED:
                match next_:
                    case FallbackScheduleEntryStatus.REOPENED | FallbackScheduleEntryStatus.ARCHIVED:
                        return True
                return False
            case FallbackScheduleEntryStatus.REOPENED:
                return next_ == FallbackScheduleEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackScheduleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schedule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'fallback schedule entry'} {self.code}"

    def effective_value(self) -> float:
        return round(self.weight + float(self.schema_version), 2)

    def copy(self) -> FallbackScheduleEntry:
        return FallbackScheduleEntry(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            weight=self.weight,
            schema_version=self.schema_version,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_schedule_entry(code: str, title: str) -> FallbackScheduleEntry:
    """Starts a fallback schedule entry in status open."""
    return FallbackScheduleEntry(
        code=code,
        title=title,
        timezone="",
        weight=0.0,
        schema_version=0,
        pinned=False,
        status=FallbackScheduleEntryStatus.OPEN,
    )


class FallbackScheduleEntryRule(Protocol):
    """A rule a fallback schedule entry must pass. Check returns its problems, or none."""

    def check(self, item: FallbackScheduleEntry) -> list[str]: ...


@dataclass
class FallbackScheduleEntryAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: FallbackScheduleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is duplicated"]
        return []


@dataclass
class FallbackScheduleEntryCodeLengthRule:
    max_length: int

    def check(self, item: FallbackScheduleEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackScheduleEntryCodePrefixRule:
    prefix: str

    def check(self, item: FallbackScheduleEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackScheduleEntryWeightRangeRule:
    min: float
    max: float

    def check(self, item: FallbackScheduleEntry) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackScheduleEntryRequiredTimezoneRule:
    message: str

    def check(self, item: FallbackScheduleEntry) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackScheduleEntryPinnedGuardRule:
    limit: float

    def check(self, item: FallbackScheduleEntry) -> list[str]:
        if item.pinned and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while pinned"]
        return []


@dataclass
class FallbackScheduleEntryValidator:
    """Runs every rule of a fallback schedule entry."""

    rules: list[FallbackScheduleEntryRule]

    def validate(self, item: FallbackScheduleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackScheduleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackScheduleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schedule_entry_validator() -> FallbackScheduleEntryValidator:
    return FallbackScheduleEntryValidator(
        rules=[FallbackScheduleEntryAllowedTimezoneRule(allowed=["pending", "seasonal", "rolling"]), FallbackScheduleEntryCodeLengthRule(max_length=1000), FallbackScheduleEntryCodePrefixRule(prefix="Q"), FallbackScheduleEntryWeightRangeRule(min=6.3, max=2807.2), FallbackScheduleEntryRequiredTimezoneRule(message="fallback schedule entry needs a value"), FallbackScheduleEntryPinnedGuardRule(limit=7.7)],
    )


@dataclass
class FallbackScheduleEntryView:
    """How screens and exports show a fallback schedule entry."""

    code_text: str
    title_text: str
    timezone: str
    weight: str
    schema_version_text: str
    pinned: str
    status_label: str


def to_fallback_schedule_entry_view(item: FallbackScheduleEntry) -> FallbackScheduleEntryView:
    return FallbackScheduleEntryView(
        code_text=item.code,
        title_text=truncate(item.title, 80),
        timezone=truncate(item.timezone, 64),
        weight=format(item.weight, ".2f"),
        schema_version_text=str(item.schema_version),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schedule_entry_views(items: list[FallbackScheduleEntry]) -> list[FallbackScheduleEntryView]:
    views: list[FallbackScheduleEntryView] = []
    for item in items:
        views.append(to_fallback_schedule_entry_view(item))
    return views


def sum_fallback_schedule_entry_view(view: FallbackScheduleEntryView) -> float:
    parsed_weight = float(view.weight)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_weight + float(parsed_schema_version)


def fallback_schedule_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def fallback_schedule_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62170.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62170.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_schedule_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-schedule-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
