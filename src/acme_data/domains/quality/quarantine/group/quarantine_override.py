"""Quarantine overrides: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_checkpoint.fallback_check_run_checkpoint import (
    FallbackCheckRunCheckpoint,
    fallback_check_run_checkpoint_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineOverrideStatus(StrEnum):
    """Where a quarantine override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineOverride:
    """The record of a quarantine override and its current status."""

    code: str
    title: str
    checksum: str
    duration_minutes: int
    ends_at: int
    summary: str
    owner_team: str
    accuracy: float
    attempts: int
    segment: str
    status: QuarantineOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineOverrideStatus) -> bool:
        match self.status:
            case QuarantineOverrideStatus.OPEN:
                return next_ == QuarantineOverrideStatus.IN_REVIEW or next_ == QuarantineOverrideStatus.ARCHIVED
            case QuarantineOverrideStatus.IN_REVIEW:
                return next_ == QuarantineOverrideStatus.RESOLVED or next_ == QuarantineOverrideStatus.ARCHIVED
            case QuarantineOverrideStatus.RESOLVED:
                match next_:
                    case QuarantineOverrideStatus.ARCHIVED:
                        return True
                return False
            case QuarantineOverrideStatus.REOPENED:
                return next_ == QuarantineOverrideStatus.ARCHIVED
        return False

    def move_to(self, next_: QuarantineOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) + self.accuracy, 2)

    def copy(self) -> QuarantineOverride:
        return QuarantineOverride(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            ends_at=self.ends_at,
            summary=self.summary,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            attempts=self.attempts,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_quarantine_override(code: str, title: str) -> QuarantineOverride:
    """Starts a quarantine override in status open."""
    return QuarantineOverride(
        code=code,
        title=title,
        checksum="",
        duration_minutes=0,
        ends_at=0,
        summary="",
        owner_team="",
        accuracy=0.0,
        attempts=0,
        segment="",
        status=QuarantineOverrideStatus.OPEN,
    )


class QuarantineOverrideRule(Protocol):
    """A rule a quarantine override must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineOverride) -> list[str]: ...


@dataclass
class QuarantineOverrideAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QuarantineOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class QuarantineOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineOverride) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineOverrideCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineOverrideRequiredTitleRule:
    message: str

    def check(self, item: QuarantineOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineOverrideValidator:
    """Runs every rule of a quarantine override."""

    rules: list[QuarantineOverrideRule]

    def validate(self, item: QuarantineOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_override_validator() -> QuarantineOverrideValidator:
    return QuarantineOverrideValidator(
        rules=[QuarantineOverrideAllowedTitleRule(allowed=[]), QuarantineOverrideAttemptsRangeRule(min=1000, max=86400), QuarantineOverrideCodeLengthRule(max_length=1000), QuarantineOverrideRequiredTitleRule(message="quarantine override needs a value")],
    )


@dataclass
class QuarantineOverrideView:
    """How screens and exports show a quarantine override."""

    code: str
    title: str
    checksum: str
    duration_minutes: str
    ends_at: str
    summary: str
    owner_team: str
    accuracy: str
    attempts_text: str
    segment: str
    status_label: str


def to_quarantine_override_view(item: QuarantineOverride) -> QuarantineOverrideView:
    return QuarantineOverrideView(
        code=truncate(item.code, 64),
        title=item.title,
        checksum=item.checksum,
        duration_minutes=str(item.duration_minutes),
        ends_at=str(item.ends_at),
        summary=item.summary,
        owner_team=truncate(item.owner_team, 80),
        accuracy=format(item.accuracy, ".2f"),
        attempts_text=str(item.attempts),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_override_views(items: list[QuarantineOverride]) -> list[QuarantineOverrideView]:
    views: list[QuarantineOverrideView] = []
    for item in items:
        views.append(to_quarantine_override_view(item))
    return views


def sum_quarantine_override_view(view: QuarantineOverrideView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ends_at = int(view.ends_at)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_duration_minutes) + float(parsed_ends_at) + parsed_accuracy


@dataclass
class QuarantineOverrideReport:
    """Totals of quarantine overrides by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_quarantine_override_report(
    title: str,
    items: list[QuarantineOverride],
    clock: Clock,
) -> QuarantineOverrideReport:
    groups: dict[str, list[QuarantineOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return QuarantineOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_quarantine_override_code(code: str) -> str:
    """Puts a quarantine override code in its canonical QO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QO-"):
        return clean
    return f"QO-{clean.replace(' ', '-')}"


def probe_quarantine_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def quarantine_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_check_run_checkpoints_for_override(
    items: list[FallbackCheckRunCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_quarantine_overrides_from_checkpoint(
    items: list[FallbackCheckRunCheckpoint],
) -> list[QuarantineOverride]:
    out: list[QuarantineOverride] = []
    for item in items:
        derived = new_quarantine_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_quarantine_override(item: QuarantineOverride) -> float:
    return fallback_check_run_checkpoint_weight(5, True)
