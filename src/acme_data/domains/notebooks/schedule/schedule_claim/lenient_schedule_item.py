"""Lenient schedule items: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientScheduleItemStatus(StrEnum):
    """Where a lenient schedule item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientScheduleItem:
    """The record of a lenient schedule item and its current status."""

    code: str
    title: str
    freshness_hours: int
    name: str
    region: str
    status: LenientScheduleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientScheduleItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientScheduleItemStatus) -> bool:
        match self.status:
            case LenientScheduleItemStatus.OPEN:
                match next_:
                    case LenientScheduleItemStatus.REOPENED:
                        return True
                return False
            case LenientScheduleItemStatus.IN_REVIEW:
                match next_:
                    case LenientScheduleItemStatus.REOPENED | LenientScheduleItemStatus.ARCHIVED:
                        return True
                return False
            case LenientScheduleItemStatus.RESOLVED:
                return next_ == LenientScheduleItemStatus.REOPENED or next_ == LenientScheduleItemStatus.ARCHIVED
            case LenientScheduleItemStatus.REOPENED:
                return next_ == LenientScheduleItemStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientScheduleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schedule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> LenientScheduleItem:
        return LenientScheduleItem(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            name=self.name,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_schedule_item(code: str, title: str) -> LenientScheduleItem:
    """Starts a lenient schedule item in status open."""
    return LenientScheduleItem(
        code=code,
        title=title,
        freshness_hours=0,
        name="",
        region="",
        status=LenientScheduleItemStatus.OPEN,
    )


class LenientScheduleItemRule(Protocol):
    """A rule a lenient schedule item must pass. Check returns its problems, or none."""

    def check(self, item: LenientScheduleItem) -> list[str]: ...


@dataclass
class LenientScheduleItemRequiredNameRule:
    message: str

    def check(self, item: LenientScheduleItem) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientScheduleItemAllowedRegionRule:
    allowed: list[str]

    def check(self, item: LenientScheduleItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is not allowed"]
        return []


@dataclass
class LenientScheduleItemRegionLengthRule:
    max_length: int

    def check(self, item: LenientScheduleItem) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientScheduleItemValidator:
    """Runs every rule of a lenient schedule item."""

    rules: list[LenientScheduleItemRule]

    def validate(self, item: LenientScheduleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientScheduleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientScheduleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schedule_item_validator() -> LenientScheduleItemValidator:
    return LenientScheduleItemValidator(
        rules=[LenientScheduleItemRequiredNameRule(message="lenient schedule item needs a value"), LenientScheduleItemAllowedRegionRule(allowed=["manual", "tiered"]), LenientScheduleItemRegionLengthRule(max_length=80)],
    )


@dataclass
class LenientScheduleItemView:
    """How screens and exports show a lenient schedule item."""

    code: str
    title: str
    freshness_hours: str
    name: str
    region: str
    status_label: str


def to_lenient_schedule_item_view(item: LenientScheduleItem) -> LenientScheduleItemView:
    return LenientScheduleItemView(
        code=item.code,
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        name=item.name,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_schedule_item_views(items: list[LenientScheduleItem]) -> list[LenientScheduleItemView]:
    views: list[LenientScheduleItemView] = []
    for item in items:
        views.append(to_lenient_schedule_item_view(item))
    return views


def sum_lenient_schedule_item_view(view: LenientScheduleItemView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


def probe_lenient_schedule_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-schedule-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_lenient_schedule_item(score: float) -> str:
    """Names the band a lenient schedule item score falls in."""
    if score < 2.8:
        return "medium"
    if score < 42.8:
        return "minimal"
    return "watch"


def lenient_schedule_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_schedule_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25857.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25857.0:
            break
        spent += amount
        accepted += 1
    return accepted
