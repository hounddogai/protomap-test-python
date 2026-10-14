"""Schedule notices: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.schedule_ledger.lenient_schedule_ledger import (
    normalize_lenient_schedule_ledger_code,
)
from acme_data.domains.notebooks.schedule.schedule_ledger.schedule_metric import ScheduleMetric
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduleNoticeStatus(StrEnum):
    """Where a schedule notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleNotice:
    """A schedule notice. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    window_days: int
    country: str
    status: ScheduleNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleNoticeStatus) -> bool:
        match self.status:
            case ScheduleNoticeStatus.OPEN:
                match next_:
                    case ScheduleNoticeStatus.REOPENED | ScheduleNoticeStatus.ARCHIVED:
                        return True
                return False
            case ScheduleNoticeStatus.IN_REVIEW:
                return next_ == ScheduleNoticeStatus.ARCHIVED
            case ScheduleNoticeStatus.RESOLVED:
                match next_:
                    case ScheduleNoticeStatus.REOPENED | ScheduleNoticeStatus.ARCHIVED:
                        return True
                return False
            case ScheduleNoticeStatus.REOPENED:
                return next_ == ScheduleNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduleNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.version) * float(self.window_days), 2)

    def copy(self) -> ScheduleNotice:
        return ScheduleNotice(
            code=self.code,
            label=self.label,
            version=self.version,
            window_days=self.window_days,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_schedule_notice(code: str, label: str) -> ScheduleNotice:
    """Starts a schedule notice in status open."""
    return ScheduleNotice(
        code=code,
        label=label,
        version=0,
        window_days=0,
        country="",
        status=ScheduleNoticeStatus.OPEN,
    )


class ScheduleNoticeRule(Protocol):
    """A rule a schedule notice must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleNotice) -> list[str]: ...


@dataclass
class ScheduleNoticeRequiredCountryRule:
    message: str

    def check(self, item: ScheduleNotice) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleNoticeRequiredLabelRule:
    message: str

    def check(self, item: ScheduleNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleNoticeVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleNotice) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleNoticeRequiredCodeRule:
    message: str

    def check(self, item: ScheduleNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleNoticeValidator:
    """Runs every rule of a schedule notice."""

    rules: list[ScheduleNoticeRule]

    def validate(self, item: ScheduleNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_notice_validator() -> ScheduleNoticeValidator:
    return ScheduleNoticeValidator(
        rules=[ScheduleNoticeRequiredCountryRule(message="schedule notice needs a value"), ScheduleNoticeRequiredLabelRule(message="schedule notice needs a value"), ScheduleNoticeVersionRangeRule(min=1000, max=3600), ScheduleNoticeRequiredCodeRule(message="schedule notice needs a value")],
    )


def classify_schedule_notice(score: float) -> str:
    """Names the band a schedule notice score falls in."""
    if score < 12.3:
        return "watch"
    if score < 43.8:
        return "minimal"
    if score < 64.1:
        return "low"
    if score < 79.6:
        return "critical"
    return "ok"


def schedule_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24746.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24746.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_schedule_notice_code(code: str) -> str:
    """Puts a schedule notice code in its canonical SN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SN-"):
        return clean
    return f"SN-{clean.replace(' ', '-')}"


def schedule_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_schedule_metrics_for_notice(items: list[ScheduleMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_schedule_notices_from_metric(items: list[ScheduleMetric]) -> list[ScheduleNotice]:
    out: list[ScheduleNotice] = []
    for item in items:
        derived = new_schedule_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_schedule_notice(item: ScheduleNotice) -> str:
    return normalize_lenient_schedule_ledger_code(item.code)
