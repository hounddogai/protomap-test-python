"""Scheduled tag policy tiers: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.preference.seasonal_tag_policy_entry import (
    SeasonalTagPolicyEntry,
    normalize_seasonal_tag_policy_entry_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledTagPolicyTierStatus(StrEnum):
    """Where a scheduled tag policy tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledTagPolicyTier:
    """A scheduled tag policy tier. Its code is unique within a tenant."""

    code: str
    name: str
    bytes_scanned: int
    external_ref: str
    phone: str
    reviewer: str
    locale: str
    row_count: int
    cost: float
    starts_at: int
    status: ScheduledTagPolicyTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTagPolicyTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTagPolicyTierStatus) -> bool:
        match self.status:
            case ScheduledTagPolicyTierStatus.PLANNED:
                match next_:
                    case ScheduledTagPolicyTierStatus.SCHEDULED:
                        return True
                return False
            case ScheduledTagPolicyTierStatus.SCHEDULED:
                match next_:
                    case ScheduledTagPolicyTierStatus.IN_PROGRESS | ScheduledTagPolicyTierStatus.COMPLETED:
                        return True
                return False
            case ScheduledTagPolicyTierStatus.IN_PROGRESS:
                match next_:
                    case ScheduledTagPolicyTierStatus.COMPLETED | ScheduledTagPolicyTierStatus.CANCELLED:
                        return True
                return False
            case ScheduledTagPolicyTierStatus.COMPLETED:
                match next_:
                    case ScheduledTagPolicyTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledTagPolicyTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled tag policy tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.row_count) - float(self.bytes_scanned), 2)

    def copy(self) -> ScheduledTagPolicyTier:
        return ScheduledTagPolicyTier(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            external_ref=self.external_ref,
            phone=self.phone,
            reviewer=self.reviewer,
            locale=self.locale,
            row_count=self.row_count,
            cost=self.cost,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_tag_policy_tier(code: str, name: str) -> ScheduledTagPolicyTier:
    """Starts a scheduled tag policy tier in status planned."""
    return ScheduledTagPolicyTier(
        code=code,
        name=name,
        bytes_scanned=0,
        external_ref="",
        phone="",
        reviewer="",
        locale="",
        row_count=0,
        cost=0.0,
        starts_at=0,
        status=ScheduledTagPolicyTierStatus.PLANNED,
    )


class ScheduledTagPolicyTierRule(Protocol):
    """A rule a scheduled tag policy tier must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTagPolicyTier) -> list[str]: ...


@dataclass
class ScheduledTagPolicyTierRequiredNameRule:
    message: str

    def check(self, item: ScheduledTagPolicyTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTagPolicyTierRequiredExternalRefRule:
    message: str

    def check(self, item: ScheduledTagPolicyTier) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTagPolicyTierStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledTagPolicyTier) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledTagPolicyTierValidator:
    """Runs every rule of a scheduled tag policy tier."""

    rules: list[ScheduledTagPolicyTierRule]

    def validate(self, item: ScheduledTagPolicyTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledTagPolicyTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTagPolicyTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_tag_policy_tier_validator() -> ScheduledTagPolicyTierValidator:
    return ScheduledTagPolicyTierValidator(
        rules=[ScheduledTagPolicyTierRequiredNameRule(message="scheduled tag policy tier needs this field"), ScheduledTagPolicyTierRequiredExternalRefRule(message="scheduled tag policy tier needs a value"), ScheduledTagPolicyTierStartsAtRangeRule(min=32, max=64)],
    )


class ScheduledTagPolicyTierModifier(Protocol):
    """One step of the scheduled tag policy tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTagPolicyTier, value: float) -> float: ...


@dataclass
class PercentScheduledTagPolicyTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledTagPolicyTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledTagPolicyTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledTagPolicyTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledTagPolicyTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledTagPolicyTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledTagPolicyTierEngine:
    """Runs the scheduled tag policy tier steps in order and keeps a trace of each."""

    steps: list[ScheduledTagPolicyTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledTagPolicyTier) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledTagPolicyTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_tag_policy_tier_engine() -> ScheduledTagPolicyTierEngine:
    return ScheduledTagPolicyTierEngine(
        steps=[PercentScheduledTagPolicyTierAdjuster(percent=8.6), RoundingScheduledTagPolicyTierAdjuster(step=1.0), TieredScheduledTagPolicyTierAdjuster(bounds=[1580.0, 2319.0, 8309.0, 9464.0], rates=[1.19, 1.16, 1.13, 1.16])],
        trace=[],
        floor=4.0,
        ceiling=95512.2,
    )


@dataclass
class ScheduledTagPolicyTierView:
    """How screens and exports show a scheduled tag policy tier."""

    code_text: str
    name: str
    bytes_scanned_text: str
    external_ref: str
    phone_text: str
    reviewer: str
    locale: str
    row_count: str
    cost: str
    starts_at: str
    status_label: str


def to_scheduled_tag_policy_tier_view(item: ScheduledTagPolicyTier) -> ScheduledTagPolicyTierView:
    return ScheduledTagPolicyTierView(
        code_text=item.code,
        name=item.name,
        bytes_scanned_text=str(item.bytes_scanned),
        external_ref=item.external_ref,
        phone_text=item.phone,
        reviewer=truncate(item.reviewer, 64),
        locale=item.locale,
        row_count=str(item.row_count),
        cost=format(item.cost, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_tag_policy_tier_views(items: list[ScheduledTagPolicyTier]) -> list[ScheduledTagPolicyTierView]:
    views: list[ScheduledTagPolicyTierView] = []
    for item in items:
        views.append(to_scheduled_tag_policy_tier_view(item))
    return views


def sum_scheduled_tag_policy_tier_view(view: ScheduledTagPolicyTierView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_row_count = int(view.row_count)
    parsed_cost = float(view.cost)
    return float(parsed_bytes_scanned) + float(parsed_row_count) + parsed_cost


def scheduled_tag_policy_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_scheduled_tag_policy_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_seasonal_tag_policy_entries_for_tier(items: list[SeasonalTagPolicyEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_scheduled_tag_policy_tiers_from_entry(
    items: list[SeasonalTagPolicyEntry],
) -> list[ScheduledTagPolicyTier]:
    out: list[ScheduledTagPolicyTier] = []
    for item in items:
        derived = new_scheduled_tag_policy_tier(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_scheduled_tag_policy_tier(item: ScheduledTagPolicyTier) -> str:
    return normalize_seasonal_tag_policy_entry_code(item.code)
