"""Strict check run audits: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.profile_budget.primary_profile_budget import (
    normalize_primary_profile_budget_code,
)
from acme_data.domains.quality.profile.profile_budget.profile_template import ProfileTemplate
from acme_data.kit.text import normalize


class StrictCheckRunAuditStatus(StrEnum):
    """Where a strict check run audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictCheckRunAudit:
    """One strict check run audit, with what the planners need to act on it."""

    code: str
    name: str
    duration_minutes: int
    drift: float
    sequence: int
    capacity: int
    owner_team: str
    status: StrictCheckRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCheckRunAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictCheckRunAuditStatus) -> bool:
        match self.status:
            case StrictCheckRunAuditStatus.DRAFT:
                return next_ == StrictCheckRunAuditStatus.PENDING or next_ == StrictCheckRunAuditStatus.SUSPENDED
            case StrictCheckRunAuditStatus.PENDING:
                return next_ == StrictCheckRunAuditStatus.ACTIVE or next_ == StrictCheckRunAuditStatus.SUSPENDED
            case StrictCheckRunAuditStatus.ACTIVE:
                match next_:
                    case StrictCheckRunAuditStatus.SUSPENDED | StrictCheckRunAuditStatus.CLOSED:
                        return True
                return False
            case StrictCheckRunAuditStatus.SUSPENDED:
                match next_:
                    case StrictCheckRunAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCheckRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict check run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict check run audit'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.sequence) * float(self.capacity), 2)

    def copy(self) -> StrictCheckRunAudit:
        return StrictCheckRunAudit(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            drift=self.drift,
            sequence=self.sequence,
            capacity=self.capacity,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_check_run_audit(code: str, name: str) -> StrictCheckRunAudit:
    """Starts a strict check run audit in status draft."""
    return StrictCheckRunAudit(
        code=code,
        name=name,
        duration_minutes=0,
        drift=0.0,
        sequence=0,
        capacity=0,
        owner_team="",
        status=StrictCheckRunAuditStatus.DRAFT,
    )


class StrictCheckRunAuditRule(Protocol):
    """A rule a strict check run audit must pass. Check returns its problems, or none."""

    def check(self, item: StrictCheckRunAudit) -> list[str]: ...


@dataclass
class StrictCheckRunAuditSequenceRangeRule:
    min: int
    max: int

    def check(self, item: StrictCheckRunAudit) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCheckRunAuditRequiredCodeRule:
    message: str

    def check(self, item: StrictCheckRunAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCheckRunAuditRequiredOwnerTeamRule:
    message: str

    def check(self, item: StrictCheckRunAudit) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCheckRunAuditDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: StrictCheckRunAudit) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCheckRunAuditValidator:
    """Runs every rule of a strict check run audit."""

    rules: list[StrictCheckRunAuditRule]

    def validate(self, item: StrictCheckRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCheckRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCheckRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_check_run_audit_validator() -> StrictCheckRunAuditValidator:
    return StrictCheckRunAuditValidator(
        rules=[StrictCheckRunAuditSequenceRangeRule(min=255, max=86400), StrictCheckRunAuditRequiredCodeRule(message="strict check run audit needs this field"), StrictCheckRunAuditRequiredOwnerTeamRule(message="strict check run audit needs a value"), StrictCheckRunAuditDurationMinutesRangeRule(min=16, max=86400)],
    )


@dataclass
class StrictCheckRunAuditView:
    """How screens and exports show a strict check run audit."""

    code_text: str
    name: str
    duration_minutes: str
    drift: str
    sequence_text: str
    capacity: str
    owner_team: str
    status_label: str


def to_strict_check_run_audit_view(item: StrictCheckRunAudit) -> StrictCheckRunAuditView:
    return StrictCheckRunAuditView(
        code_text=item.code,
        name=item.name,
        duration_minutes=str(item.duration_minutes),
        drift=format(item.drift, ".2f"),
        sequence_text=str(item.sequence),
        capacity=str(item.capacity),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_strict_check_run_audit_views(items: list[StrictCheckRunAudit]) -> list[StrictCheckRunAuditView]:
    views: list[StrictCheckRunAuditView] = []
    for item in items:
        views.append(to_strict_check_run_audit_view(item))
    return views


def sum_strict_check_run_audit_view(view: StrictCheckRunAuditView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_drift = float(view.drift)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_duration_minutes) + parsed_drift + float(parsed_sequence)


def strict_check_run_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_strict_check_run_audit(score: float) -> str:
    """Names the band a strict check run audit score falls in."""
    if score < 15.5:
        return "watch"
    if score < 58.0:
        return "low"
    if score < 94.5:
        return "minimal"
    return "high"


def summarize_profile_templates_for_audit(items: list[ProfileTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_strict_check_run_audits_from_template(items: list[ProfileTemplate]) -> list[StrictCheckRunAudit]:
    out: list[StrictCheckRunAudit] = []
    for item in items:
        derived = new_strict_check_run_audit(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_strict_check_run_audit(item: StrictCheckRunAudit) -> str:
    return normalize_primary_profile_budget_code(item.code)
