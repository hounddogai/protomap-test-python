"""Schedule tiers: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_profile.scheduled_export_profile import (
    ScheduledExportProfile,
    scheduled_export_profile_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ScheduleTierStatus(StrEnum):
    """Where a schedule tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduleTier:
    """One schedule tier, with what the planners need to act on it."""

    code: str
    title: str
    created_at: int
    notes: str
    currency: str
    retries: int
    discount: float
    job_id: str
    margin: float
    grace_days: int
    status: ScheduleTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduleTierStatus) -> bool:
        match self.status:
            case ScheduleTierStatus.NEW:
                return next_ == ScheduleTierStatus.FAILED
            case ScheduleTierStatus.QUEUED:
                return next_ == ScheduleTierStatus.DONE or next_ == ScheduleTierStatus.FAILED
            case ScheduleTierStatus.RUNNING:
                match next_:
                    case ScheduleTierStatus.FAILED:
                        return True
                return False
            case ScheduleTierStatus.DONE:
                return next_ == ScheduleTierStatus.FAILED
        return False

    def move_to(self, next_: ScheduleTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.discount + float(self.created_at), 2)

    def copy(self) -> ScheduleTier:
        return ScheduleTier(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            notes=self.notes,
            currency=self.currency,
            retries=self.retries,
            discount=self.discount,
            job_id=self.job_id,
            margin=self.margin,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schedule_tier(code: str, title: str) -> ScheduleTier:
    """Starts a schedule tier in status new."""
    return ScheduleTier(
        code=code,
        title=title,
        created_at=0,
        notes="",
        currency="",
        retries=0,
        discount=0.0,
        job_id="",
        margin=0.0,
        grace_days=0,
        status=ScheduleTierStatus.NEW,
    )


class ScheduleTierRule(Protocol):
    """A rule a schedule tier must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleTier) -> list[str]: ...


@dataclass
class ScheduleTierRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleTier) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ScheduleTierCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleTierCurrencyLengthRule:
    max_length: int

    def check(self, item: ScheduleTier) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleTierValidator:
    """Runs every rule of a schedule tier."""

    rules: list[ScheduleTierRule]

    def validate(self, item: ScheduleTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_tier_validator() -> ScheduleTierValidator:
    return ScheduleTierValidator(
        rules=[ScheduleTierRetriesRangeRule(min=32, max=255), ScheduleTierCodePrefixRule(prefix="ACM"), ScheduleTierCurrencyLengthRule(max_length=80)],
    )


@dataclass
class ScheduleTierView:
    """How screens and exports show a schedule tier."""

    code: str
    title: str
    created_at: str
    notes_text: str
    currency_text: str
    retries_text: str
    discount: str
    job_id: str
    margin: str
    grace_days: str
    status_label: str


def to_schedule_tier_view(item: ScheduleTier) -> ScheduleTierView:
    return ScheduleTierView(
        code=truncate(item.code, 64),
        title=item.title,
        created_at=str(item.created_at),
        notes_text=item.notes,
        currency_text=truncate(item.currency, 120),
        retries_text=str(item.retries),
        discount=format(item.discount, ".2f"),
        job_id=item.job_id,
        margin=format(item.margin, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_tier_views(items: list[ScheduleTier]) -> list[ScheduleTierView]:
    views: list[ScheduleTierView] = []
    for item in items:
        views.append(to_schedule_tier_view(item))
    return views


def sum_schedule_tier_view(view: ScheduleTierView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_retries = int(view.retries_text)
    parsed_discount = float(view.discount)
    return float(parsed_created_at) + float(parsed_retries) + parsed_discount


def merge_schedule_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schedule_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_export_profiles_for_tier(items: list[ScheduledExportProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_schedule_tiers_from_profile(items: list[ScheduledExportProfile]) -> list[ScheduleTier]:
    out: list[ScheduleTier] = []
    for item in items:
        derived = new_schedule_tier(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_schedule_tier(item: ScheduleTier) -> str:
    return scheduled_export_profile_bucket(item.weighted_exposure())
