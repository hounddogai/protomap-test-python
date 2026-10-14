"""Strict guardrail schedules: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class StrictGuardrailScheduleStatus(StrEnum):
    """Where a strict guardrail schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictGuardrailSchedule:
    """A strict guardrail schedule as the guardrail team keeps it."""

    code: str
    label: str
    sample_rate: float
    reviewer: str
    weight: float
    archived: bool
    expires_at: int
    tags: list[str]
    region: str
    duration_minutes: int
    limit: int
    status: StrictGuardrailScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGuardrailScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictGuardrailScheduleStatus) -> bool:
        match self.status:
            case StrictGuardrailScheduleStatus.CREATED:
                match next_:
                    case StrictGuardrailScheduleStatus.RETIRED:
                        return True
                return False
            case StrictGuardrailScheduleStatus.VALIDATED:
                match next_:
                    case StrictGuardrailScheduleStatus.PUBLISHED:
                        return True
                return False
            case StrictGuardrailScheduleStatus.PUBLISHED:
                return next_ == StrictGuardrailScheduleStatus.RETIRED
        return False

    def move_to(self, next_: StrictGuardrailScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict guardrail schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.expires_at), 2)

    def copy(self) -> StrictGuardrailSchedule:
        return StrictGuardrailSchedule(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            reviewer=self.reviewer,
            weight=self.weight,
            archived=self.archived,
            expires_at=self.expires_at,
            tags=self.tags,
            region=self.region,
            duration_minutes=self.duration_minutes,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_guardrail_schedule(code: str, label: str) -> StrictGuardrailSchedule:
    """Starts a strict guardrail schedule in status created."""
    return StrictGuardrailSchedule(
        code=code,
        label=label,
        sample_rate=0.0,
        reviewer="",
        weight=0.0,
        archived=False,
        expires_at=0,
        tags=[],
        region="",
        duration_minutes=0,
        limit=0,
        status=StrictGuardrailScheduleStatus.CREATED,
    )


class StrictGuardrailScheduleRule(Protocol):
    """A rule a strict guardrail schedule must pass. Check returns its problems, or none."""

    def check(self, item: StrictGuardrailSchedule) -> list[str]: ...


@dataclass
class StrictGuardrailScheduleAllowedRegionRule:
    allowed: list[str]

    def check(self, item: StrictGuardrailSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is inconsistent"]
        return []


@dataclass
class StrictGuardrailScheduleRequiredRegionRule:
    message: str

    def check(self, item: StrictGuardrailSchedule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGuardrailScheduleCodeLengthRule:
    max_length: int

    def check(self, item: StrictGuardrailSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGuardrailScheduleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: StrictGuardrailSchedule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class StrictGuardrailScheduleValidator:
    """Runs every rule of a strict guardrail schedule."""

    rules: list[StrictGuardrailScheduleRule]

    def validate(self, item: StrictGuardrailSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictGuardrailSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGuardrailSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_guardrail_schedule_validator() -> StrictGuardrailScheduleValidator:
    return StrictGuardrailScheduleValidator(
        rules=[StrictGuardrailScheduleAllowedRegionRule(allowed=[]), StrictGuardrailScheduleRequiredRegionRule(message="strict guardrail schedule needs this field"), StrictGuardrailScheduleCodeLengthRule(max_length=80), StrictGuardrailScheduleTagsLimitRule(max_count=16, banned=[])],
    )


@dataclass
class StrictGuardrailScheduleView:
    """How screens and exports show a strict guardrail schedule."""

    code_text: str
    label: str
    sample_rate_text: str
    reviewer: str
    weight_text: str
    archived: str
    expires_at_text: str
    region: str
    duration_minutes_text: str
    limit: str
    status_label: str


def to_strict_guardrail_schedule_view(item: StrictGuardrailSchedule) -> StrictGuardrailScheduleView:
    return StrictGuardrailScheduleView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 64),
        sample_rate_text=format(item.sample_rate, ".2f"),
        reviewer=item.reviewer,
        weight_text=format(item.weight, ".2f"),
        archived=f"{item.archived}",
        expires_at_text=str(item.expires_at),
        region=item.region,
        duration_minutes_text=str(item.duration_minutes),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_strict_guardrail_schedule_views(items: list[StrictGuardrailSchedule]) -> list[StrictGuardrailScheduleView]:
    views: list[StrictGuardrailScheduleView] = []
    for item in items:
        views.append(to_strict_guardrail_schedule_view(item))
    return views


def sum_strict_guardrail_schedule_view(view: StrictGuardrailScheduleView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_weight = float(view.weight_text)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_sample_rate + parsed_weight + float(parsed_expires_at)


def normalize_strict_guardrail_schedule_code(code: str) -> str:
    """Puts a strict guardrail schedule code in its canonical SGS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SGS-"):
        return clean
    return f"SGS-{clean.replace(' ', '-')}"


def strict_guardrail_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def strict_guardrail_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_guardrail_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
