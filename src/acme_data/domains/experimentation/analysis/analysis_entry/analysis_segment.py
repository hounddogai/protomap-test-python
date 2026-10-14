"""Analysis segments: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AnalysisSegmentStatus(StrEnum):
    """Where a analysis segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AnalysisSegment:
    """One analysis segment, with what the planners need to act on it."""

    code: str
    label: str
    score: float
    limit: int
    grace_days: int
    name: str
    status: AnalysisSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AnalysisSegmentStatus) -> bool:
        match self.status:
            case AnalysisSegmentStatus.PLANNED:
                return next_ == AnalysisSegmentStatus.CANCELLED
            case AnalysisSegmentStatus.SCHEDULED:
                match next_:
                    case AnalysisSegmentStatus.COMPLETED:
                        return True
                return False
            case AnalysisSegmentStatus.IN_PROGRESS:
                match next_:
                    case AnalysisSegmentStatus.COMPLETED | AnalysisSegmentStatus.CANCELLED:
                        return True
                return False
            case AnalysisSegmentStatus.COMPLETED:
                match next_:
                    case AnalysisSegmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.limit) + float(self.grace_days), 2)

    def copy(self) -> AnalysisSegment:
        return AnalysisSegment(
            code=self.code,
            label=self.label,
            score=self.score,
            limit=self.limit,
            grace_days=self.grace_days,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_segment(code: str, label: str) -> AnalysisSegment:
    """Starts a analysis segment in status planned."""
    return AnalysisSegment(
        code=code,
        label=label,
        score=0.0,
        limit=0,
        grace_days=0,
        name="",
        status=AnalysisSegmentStatus.PLANNED,
    )


class AnalysisSegmentRule(Protocol):
    """A rule a analysis segment must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisSegment) -> list[str]: ...


@dataclass
class AnalysisSegmentNameLengthRule:
    max_length: int

    def check(self, item: AnalysisSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisSegmentCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: AnalysisSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class AnalysisSegmentCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisSegmentValidator:
    """Runs every rule of a analysis segment."""

    rules: list[AnalysisSegmentRule]

    def validate(self, item: AnalysisSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_segment_validator() -> AnalysisSegmentValidator:
    return AnalysisSegmentValidator(
        rules=[AnalysisSegmentNameLengthRule(max_length=1000), AnalysisSegmentCodePrefixRule(prefix="X"), AnalysisSegmentAllowedNameRule(allowed=[]), AnalysisSegmentCodeLengthRule(max_length=3600)],
    )


@dataclass
class AnalysisSegmentView:
    """How screens and exports show a analysis segment."""

    code: str
    label: str
    score: str
    limit: str
    grace_days: str
    name_text: str
    status_label: str


def to_analysis_segment_view(item: AnalysisSegment) -> AnalysisSegmentView:
    return AnalysisSegmentView(
        code=item.code,
        label=item.label,
        score=format(item.score, ".2f"),
        limit=str(item.limit),
        grace_days=str(item.grace_days),
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_segment_views(items: list[AnalysisSegment]) -> list[AnalysisSegmentView]:
    views: list[AnalysisSegmentView] = []
    for item in items:
        views.append(to_analysis_segment_view(item))
    return views


def sum_analysis_segment_view(view: AnalysisSegmentView) -> float:
    parsed_score = float(view.score)
    parsed_limit = int(view.limit)
    parsed_grace_days = int(view.grace_days)
    return parsed_score + float(parsed_limit) + float(parsed_grace_days)


def merge_analysis_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def analysis_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def analysis_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63691.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63691.0:
            break
        spent += amount
        accepted += 1
    return accepted
