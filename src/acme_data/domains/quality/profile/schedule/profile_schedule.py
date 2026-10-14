"""Profile schedules: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.forecast.profile_allocation import profile_allocation_weight
from acme_data.domains.quality.profile.forecast.profile_forecast import ProfileForecast
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ProfileScheduleStatus(StrEnum):
    """Where a profile schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ProfileSchedule:
    """The record of a profile schedule and its current status."""

    code: str
    label: str
    amount: float
    checksum: str
    phone: str
    duration_minutes: int
    unit: str
    accuracy: float
    owner_team: str
    column: str
    status: ProfileScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ProfileScheduleStatus) -> bool:
        match self.status:
            case ProfileScheduleStatus.REQUESTED:
                return next_ == ProfileScheduleStatus.EXPIRED
            case ProfileScheduleStatus.GRANTED:
                return next_ == ProfileScheduleStatus.REVOKED
            case ProfileScheduleStatus.REVOKED:
                match next_:
                    case ProfileScheduleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(self.accuracy + self.amount, 2)

    def copy(self) -> ProfileSchedule:
        return ProfileSchedule(
            code=self.code,
            label=self.label,
            amount=self.amount,
            checksum=self.checksum,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            unit=self.unit,
            accuracy=self.accuracy,
            owner_team=self.owner_team,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_profile_schedule(code: str, label: str) -> ProfileSchedule:
    """Starts a profile schedule in status requested."""
    return ProfileSchedule(
        code=code,
        label=label,
        amount=0.0,
        checksum="",
        phone="",
        duration_minutes=0,
        unit="",
        accuracy=0.0,
        owner_team="",
        column="",
        status=ProfileScheduleStatus.REQUESTED,
    )


class ProfileScheduleRule(Protocol):
    """A rule a profile schedule must pass. Check returns its problems, or none."""

    def check(self, item: ProfileSchedule) -> list[str]: ...


@dataclass
class ProfileScheduleChecksumLengthRule:
    max_length: int

    def check(self, item: ProfileSchedule) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileScheduleAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ProfileSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is below minimum"]
        return []


@dataclass
class ProfileScheduleRequiredCodeRule:
    message: str

    def check(self, item: ProfileSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileScheduleValidator:
    """Runs every rule of a profile schedule."""

    rules: list[ProfileScheduleRule]

    def validate(self, item: ProfileSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_schedule_validator() -> ProfileScheduleValidator:
    return ProfileScheduleValidator(
        rules=[ProfileScheduleChecksumLengthRule(max_length=3600), ProfileScheduleAllowedChecksumRule(allowed=["rolling", "lenient", "fallback"]), ProfileScheduleRequiredCodeRule(message="profile schedule needs this field")],
    )


@dataclass
class ProfileScheduleView:
    """How screens and exports show a profile schedule."""

    code_text: str
    label: str
    amount_text: str
    checksum_text: str
    phone: str
    duration_minutes: str
    unit: str
    accuracy: str
    owner_team: str
    column_text: str
    status_label: str


def to_profile_schedule_view(item: ProfileSchedule) -> ProfileScheduleView:
    return ProfileScheduleView(
        code_text=item.code,
        label=item.label,
        amount_text=format(item.amount, ".2f"),
        checksum_text=truncate(item.checksum, 120),
        phone=item.phone,
        duration_minutes=str(item.duration_minutes),
        unit=item.unit,
        accuracy=format(item.accuracy, ".2f"),
        owner_team=truncate(item.owner_team, 64),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_profile_schedule_views(items: list[ProfileSchedule]) -> list[ProfileScheduleView]:
    views: list[ProfileScheduleView] = []
    for item in items:
        views.append(to_profile_schedule_view(item))
    return views


def sum_profile_schedule_view(view: ProfileScheduleView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_accuracy = float(view.accuracy)
    return parsed_amount + float(parsed_duration_minutes) + parsed_accuracy


def normalize_profile_schedule_code(code: str) -> str:
    """Puts a profile schedule code in its canonical PS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PS-"):
        return clean
    return f"PS-{clean.replace(' ', '-')}"


def profile_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_profile_forecasts_for_schedule(items: list[ProfileForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_profile_schedules_from_forecast(items: list[ProfileForecast]) -> list[ProfileSchedule]:
    out: list[ProfileSchedule] = []
    for item in items:
        derived = new_profile_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_profile_schedule(item: ProfileSchedule) -> float:
    return profile_allocation_weight(9, True)
