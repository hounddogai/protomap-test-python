"""Cursor segments: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CursorSegmentStatus(StrEnum):
    """Where a cursor segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorSegment:
    """A cursor segment as the cursor team keeps it."""

    code: str
    title: str
    approved: bool
    amount: float
    minimum: float
    summary: str
    channel: str
    status: CursorSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorSegmentStatus) -> bool:
        match self.status:
            case CursorSegmentStatus.PROPOSED:
                return next_ == CursorSegmentStatus.APPROVED
            case CursorSegmentStatus.APPROVED:
                match next_:
                    case CursorSegmentStatus.REJECTED | CursorSegmentStatus.WITHDRAWN:
                        return True
                return False
            case CursorSegmentStatus.REJECTED:
                return next_ == CursorSegmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: CursorSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(self.minimum + self.amount, 2)

    def copy(self) -> CursorSegment:
        return CursorSegment(
            code=self.code,
            title=self.title,
            approved=self.approved,
            amount=self.amount,
            minimum=self.minimum,
            summary=self.summary,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cursor_segment(code: str, title: str) -> CursorSegment:
    """Starts a cursor segment in status proposed."""
    return CursorSegment(
        code=code,
        title=title,
        approved=False,
        amount=0.0,
        minimum=0.0,
        summary="",
        channel="",
        status=CursorSegmentStatus.PROPOSED,
    )


class CursorSegmentRule(Protocol):
    """A rule a cursor segment must pass. Check returns its problems, or none."""

    def check(self, item: CursorSegment) -> list[str]: ...


@dataclass
class CursorSegmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: CursorSegment) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class CursorSegmentSummaryLengthRule:
    max_length: int

    def check(self, item: CursorSegment) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorSegmentRequiredTitleRule:
    message: str

    def check(self, item: CursorSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorSegmentValidator:
    """Runs every rule of a cursor segment."""

    rules: list[CursorSegmentRule]

    def validate(self, item: CursorSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_segment_validator() -> CursorSegmentValidator:
    return CursorSegmentValidator(
        rules=[CursorSegmentAmountRangeRule(min=3.1, max=599.3), CursorSegmentSummaryLengthRule(max_length=1000), CursorSegmentRequiredTitleRule(message="cursor segment needs a value")],
    )


@dataclass
class CursorSegmentView:
    """How screens and exports show a cursor segment."""

    code: str
    title: str
    approved: str
    amount_text: str
    minimum_text: str
    summary: str
    channel: str
    status_label: str


def to_cursor_segment_view(item: CursorSegment) -> CursorSegmentView:
    return CursorSegmentView(
        code=truncate(item.code, 64),
        title=item.title,
        approved=f"{item.approved}",
        amount_text=format(item.amount, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        summary=item.summary,
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_segment_views(items: list[CursorSegment]) -> list[CursorSegmentView]:
    views: list[CursorSegmentView] = []
    for item in items:
        views.append(to_cursor_segment_view(item))
    return views


def sum_cursor_segment_view(view: CursorSegmentView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_minimum = float(view.minimum_text)
    return parsed_amount + parsed_minimum


def merge_cursor_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cursor_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cursor_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
