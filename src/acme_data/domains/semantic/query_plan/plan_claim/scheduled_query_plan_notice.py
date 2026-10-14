"""Scheduled query plan notices: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class ScheduledQueryPlanNoticeStatus(StrEnum):
    """Where a scheduled query plan notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledQueryPlanNotice:
    """The record of a scheduled query plan notice and its current status."""

    code: str
    label: str
    weight: float
    external_ref: str
    window_days: int
    country: str
    starts_at: int
    reviewer: str
    grace_days: int
    column: str
    status: ScheduledQueryPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanNoticeStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanNoticeStatus.OPEN:
                match next_:
                    case ScheduledQueryPlanNoticeStatus.IN_REVIEW | ScheduledQueryPlanNoticeStatus.REOPENED:
                        return True
                return False
            case ScheduledQueryPlanNoticeStatus.IN_REVIEW:
                match next_:
                    case ScheduledQueryPlanNoticeStatus.RESOLVED:
                        return True
                return False
            case ScheduledQueryPlanNoticeStatus.RESOLVED:
                match next_:
                    case ScheduledQueryPlanNoticeStatus.REOPENED | ScheduledQueryPlanNoticeStatus.ARCHIVED:
                        return True
                return False
            case ScheduledQueryPlanNoticeStatus.REOPENED:
                return next_ == ScheduledQueryPlanNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledQueryPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(self.weight + float(self.window_days), 2)

    def copy(self) -> ScheduledQueryPlanNotice:
        return ScheduledQueryPlanNotice(
            code=self.code,
            label=self.label,
            weight=self.weight,
            external_ref=self.external_ref,
            window_days=self.window_days,
            country=self.country,
            starts_at=self.starts_at,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_query_plan_notice(code: str, label: str) -> ScheduledQueryPlanNotice:
    """Starts a scheduled query plan notice in status open."""
    return ScheduledQueryPlanNotice(
        code=code,
        label=label,
        weight=0.0,
        external_ref="",
        window_days=0,
        country="",
        starts_at=0,
        reviewer="",
        grace_days=0,
        column="",
        status=ScheduledQueryPlanNoticeStatus.OPEN,
    )


class ScheduledQueryPlanNoticeRule(Protocol):
    """A rule a scheduled query plan notice must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryPlanNotice) -> list[str]: ...


@dataclass
class ScheduledQueryPlanNoticeStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledQueryPlanNotice) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryPlanNoticeGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledQueryPlanNotice) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledQueryPlanNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledQueryPlanNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledQueryPlanNoticeWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryPlanNotice) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryPlanNoticeValidator:
    """Runs every rule of a scheduled query plan notice."""

    rules: list[ScheduledQueryPlanNoticeRule]

    def validate(self, item: ScheduledQueryPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledQueryPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_plan_notice_validator() -> ScheduledQueryPlanNoticeValidator:
    return ScheduledQueryPlanNoticeValidator(
        rules=[ScheduledQueryPlanNoticeStartsAtRangeRule(min=64, max=86400), ScheduledQueryPlanNoticeGraceDaysRangeRule(min=16, max=86400), ScheduledQueryPlanNoticeCodePrefixRule(prefix="X"), ScheduledQueryPlanNoticeWeightRangeRule(min=3.8, max=3969.5)],
    )


@dataclass
class ScheduledQueryPlanNoticeView:
    """How screens and exports show a scheduled query plan notice."""

    code_text: str
    label_text: str
    weight_text: str
    external_ref_text: str
    window_days: str
    country: str
    starts_at_text: str
    reviewer: str
    grace_days: str
    column: str
    status_label: str


def to_scheduled_query_plan_notice_view(item: ScheduledQueryPlanNotice) -> ScheduledQueryPlanNoticeView:
    return ScheduledQueryPlanNoticeView(
        code_text=item.code,
        label_text=item.label,
        weight_text=format(item.weight, ".2f"),
        external_ref_text=item.external_ref,
        window_days=str(item.window_days),
        country=truncate(item.country, 80),
        starts_at_text=str(item.starts_at),
        reviewer=item.reviewer,
        grace_days=str(item.grace_days),
        column=truncate(item.column, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_query_plan_notice_views(
    items: list[ScheduledQueryPlanNotice],
) -> list[ScheduledQueryPlanNoticeView]:
    views: list[ScheduledQueryPlanNoticeView] = []
    for item in items:
        views.append(to_scheduled_query_plan_notice_view(item))
    return views


def sum_scheduled_query_plan_notice_view(view: ScheduledQueryPlanNoticeView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_window_days = int(view.window_days)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_weight + float(parsed_window_days) + float(parsed_starts_at)


def classify_scheduled_query_plan_notice(score: float) -> str:
    """Names the band a scheduled query plan notice score falls in."""
    if score < 5.6:
        return "watch"
    if score < 49.9:
        return "high"
    if score < 72.3:
        return "medium"
    if score < 73.0:
        return "ok"
    return "critical"


def normalize_scheduled_query_plan_notice_code(code: str) -> str:
    """Puts a scheduled query plan notice code in its canonical SQPN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPN-"):
        return clean
    return f"SQPN-{clean.replace(' ', '-')}"
