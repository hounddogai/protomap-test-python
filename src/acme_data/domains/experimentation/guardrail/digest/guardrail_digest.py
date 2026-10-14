"""Guardrail digests: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.assignment.exposure_group import (
    ExposureGroup,
    normalize_exposure_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailDigestStatus(StrEnum):
    """Where a guardrail digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailDigest:
    """The record of a guardrail digest and its current status."""

    code: str
    name: str
    source: str
    timezone: str
    revision: int
    row_count: int
    grace_days: int
    partition: str
    status: GuardrailDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailDigestStatus) -> bool:
        match self.status:
            case GuardrailDigestStatus.PLANNED:
                match next_:
                    case GuardrailDigestStatus.COMPLETED:
                        return True
                return False
            case GuardrailDigestStatus.SCHEDULED:
                match next_:
                    case GuardrailDigestStatus.COMPLETED:
                        return True
                return False
            case GuardrailDigestStatus.IN_PROGRESS:
                return next_ == GuardrailDigestStatus.COMPLETED
            case GuardrailDigestStatus.COMPLETED:
                match next_:
                    case GuardrailDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'guardrail digest'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.grace_days) * float(self.row_count), 2)

    def copy(self) -> GuardrailDigest:
        return GuardrailDigest(
            code=self.code,
            name=self.name,
            source=self.source,
            timezone=self.timezone,
            revision=self.revision,
            row_count=self.row_count,
            grace_days=self.grace_days,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_guardrail_digest(code: str, name: str) -> GuardrailDigest:
    """Starts a guardrail digest in status planned."""
    return GuardrailDigest(
        code=code,
        name=name,
        source="",
        timezone="",
        revision=0,
        row_count=0,
        grace_days=0,
        partition="",
        status=GuardrailDigestStatus.PLANNED,
    )


class GuardrailDigestRule(Protocol):
    """A rule a guardrail digest must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailDigest) -> list[str]: ...


@dataclass
class GuardrailDigestRequiredNameRule:
    message: str

    def check(self, item: GuardrailDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailDigestTimezoneLengthRule:
    max_length: int

    def check(self, item: GuardrailDigest) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailDigestRequiredSourceRule:
    message: str

    def check(self, item: GuardrailDigest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailDigestRequiredCodeRule:
    message: str

    def check(self, item: GuardrailDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailDigestValidator:
    """Runs every rule of a guardrail digest."""

    rules: list[GuardrailDigestRule]

    def validate(self, item: GuardrailDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_digest_validator() -> GuardrailDigestValidator:
    return GuardrailDigestValidator(
        rules=[GuardrailDigestRequiredNameRule(message="guardrail digest needs a value"), GuardrailDigestTimezoneLengthRule(max_length=80), GuardrailDigestRequiredSourceRule(message="guardrail digest needs a value"), GuardrailDigestRequiredCodeRule(message="guardrail digest needs this field")],
    )


@dataclass
class GuardrailDigestView:
    """How screens and exports show a guardrail digest."""

    code: str
    name: str
    source: str
    timezone: str
    revision: str
    row_count_text: str
    grace_days: str
    partition: str
    status_label: str


def to_guardrail_digest_view(item: GuardrailDigest) -> GuardrailDigestView:
    return GuardrailDigestView(
        code=item.code,
        name=item.name,
        source=truncate(item.source, 64),
        timezone=truncate(item.timezone, 40),
        revision=str(item.revision),
        row_count_text=str(item.row_count),
        grace_days=str(item.grace_days),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_digest_views(items: list[GuardrailDigest]) -> list[GuardrailDigestView]:
    views: list[GuardrailDigestView] = []
    for item in items:
        views.append(to_guardrail_digest_view(item))
    return views


def sum_guardrail_digest_view(view: GuardrailDigestView) -> float:
    parsed_revision = int(view.revision)
    parsed_row_count = int(view.row_count_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_revision) + float(parsed_row_count) + float(parsed_grace_days)


@dataclass
class GuardrailDigestReport:
    """Totals of guardrail digests by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_guardrail_digest_report(title: str, items: list[GuardrailDigest], clock: Clock) -> GuardrailDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def guardrail_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def guardrail_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_guardrail_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_guardrail_digest(score: float) -> str:
    """Names the band a guardrail digest score falls in."""
    if score < 24.7:
        return "critical"
    if score < 35.7:
        return "watch"
    if score < 45.8:
        return "minimal"
    return "high"


def summarize_exposure_groups_for_digest(items: list[ExposureGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_guardrail_digests_from_group(items: list[ExposureGroup]) -> list[GuardrailDigest]:
    out: list[GuardrailDigest] = []
    for item in items:
        derived = new_guardrail_digest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_guardrail_digest(item: GuardrailDigest) -> str:
    return normalize_exposure_group_code(item.code)
