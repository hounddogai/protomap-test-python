"""Rolling guardrail preferences: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingGuardrailPreferenceStatus(StrEnum):
    """Where a rolling guardrail preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingGuardrailPreference:
    """A rolling guardrail preference. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    active: bool
    locale: str
    minimum: float
    contact_email: str
    notes: str
    updated_at: int
    job_id: str
    duration_minutes: int
    status: RollingGuardrailPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingGuardrailPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingGuardrailPreferenceStatus) -> bool:
        match self.status:
            case RollingGuardrailPreferenceStatus.OPEN:
                match next_:
                    case RollingGuardrailPreferenceStatus.IN_REVIEW | RollingGuardrailPreferenceStatus.RESOLVED:
                        return True
                return False
            case RollingGuardrailPreferenceStatus.IN_REVIEW:
                match next_:
                    case RollingGuardrailPreferenceStatus.RESOLVED:
                        return True
                return False
            case RollingGuardrailPreferenceStatus.RESOLVED:
                return next_ == RollingGuardrailPreferenceStatus.REOPENED or next_ == RollingGuardrailPreferenceStatus.ARCHIVED
            case RollingGuardrailPreferenceStatus.REOPENED:
                match next_:
                    case RollingGuardrailPreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingGuardrailPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling guardrail preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rolling guardrail preference'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.duration_minutes) - float(self.updated_at), 2)

    def copy(self) -> RollingGuardrailPreference:
        return RollingGuardrailPreference(
            code=self.code,
            label=self.label,
            name=self.name,
            active=self.active,
            locale=self.locale,
            minimum=self.minimum,
            contact_email=self.contact_email,
            notes=self.notes,
            updated_at=self.updated_at,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_guardrail_preference(code: str, label: str) -> RollingGuardrailPreference:
    """Starts a rolling guardrail preference in status open."""
    return RollingGuardrailPreference(
        code=code,
        label=label,
        name="",
        active=False,
        locale="",
        minimum=0.0,
        contact_email="",
        notes="",
        updated_at=0,
        job_id="",
        duration_minutes=0,
        status=RollingGuardrailPreferenceStatus.OPEN,
    )


class RollingGuardrailPreferenceRule(Protocol):
    """A rule a rolling guardrail preference must pass. Check returns its problems, or none."""

    def check(self, item: RollingGuardrailPreference) -> list[str]: ...


@dataclass
class RollingGuardrailPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: RollingGuardrailPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGuardrailPreferenceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingGuardrailPreference) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RollingGuardrailPreferenceRequiredCodeRule:
    message: str

    def check(self, item: RollingGuardrailPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailPreferenceValidator:
    """Runs every rule of a rolling guardrail preference."""

    rules: list[RollingGuardrailPreferenceRule]

    def validate(self, item: RollingGuardrailPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingGuardrailPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingGuardrailPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_guardrail_preference_validator() -> RollingGuardrailPreferenceValidator:
    return RollingGuardrailPreferenceValidator(
        rules=[RollingGuardrailPreferenceCodeLengthRule(max_length=3600), RollingGuardrailPreferenceUpdatedAtRangeRule(min=120, max=86400), RollingGuardrailPreferenceRequiredCodeRule(message="rolling guardrail preference needs an entry")],
    )


@dataclass
class RollingGuardrailPreferenceView:
    """How screens and exports show a rolling guardrail preference."""

    code: str
    label_text: str
    name: str
    active_text: str
    locale_text: str
    minimum: str
    contact_email: str
    notes: str
    updated_at_text: str
    job_id_text: str
    duration_minutes_text: str
    status_label: str


def to_rolling_guardrail_preference_view(item: RollingGuardrailPreference) -> RollingGuardrailPreferenceView:
    return RollingGuardrailPreferenceView(
        code=item.code,
        label_text=item.label,
        name=item.name,
        active_text=f"{item.active}",
        locale_text=item.locale,
        minimum=format(item.minimum, ".2f"),
        contact_email=item.contact_email,
        notes=truncate(item.notes, 64),
        updated_at_text=str(item.updated_at),
        job_id_text=item.job_id,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_guardrail_preference_views(
    items: list[RollingGuardrailPreference],
) -> list[RollingGuardrailPreferenceView]:
    views: list[RollingGuardrailPreferenceView] = []
    for item in items:
        views.append(to_rolling_guardrail_preference_view(item))
    return views


def sum_rolling_guardrail_preference_view(view: RollingGuardrailPreferenceView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_updated_at = int(view.updated_at_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_minimum + float(parsed_updated_at) + float(parsed_duration_minutes)


@dataclass
class RollingGuardrailPreferenceReport:
    """Totals of rolling guardrail preferences by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rolling_guardrail_preference_report(
    title: str,
    items: list[RollingGuardrailPreference],
    clock: Clock,
) -> RollingGuardrailPreferenceReport:
    groups: dict[str, list[RollingGuardrailPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingGuardrailPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return RollingGuardrailPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_guardrail_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_guardrail_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
