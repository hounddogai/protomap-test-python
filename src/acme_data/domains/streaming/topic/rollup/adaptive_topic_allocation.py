"""Adaptive topic allocations: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class AdaptiveTopicAllocationStatus(StrEnum):
    """Where a adaptive topic allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveTopicAllocation:
    """A adaptive topic allocation. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    margin: float
    summary: str
    sequence: int
    status: AdaptiveTopicAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTopicAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTopicAllocationStatus) -> bool:
        match self.status:
            case AdaptiveTopicAllocationStatus.OPEN:
                match next_:
                    case AdaptiveTopicAllocationStatus.RESOLVED:
                        return True
                return False
            case AdaptiveTopicAllocationStatus.IN_REVIEW:
                return next_ == AdaptiveTopicAllocationStatus.RESOLVED or next_ == AdaptiveTopicAllocationStatus.ARCHIVED
            case AdaptiveTopicAllocationStatus.RESOLVED:
                match next_:
                    case AdaptiveTopicAllocationStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveTopicAllocationStatus.REOPENED:
                return next_ == AdaptiveTopicAllocationStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveTopicAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive topic allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.margin * float(self.sequence), 2)

    def copy(self) -> AdaptiveTopicAllocation:
        return AdaptiveTopicAllocation(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            margin=self.margin,
            summary=self.summary,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_topic_allocation(code: str, title: str) -> AdaptiveTopicAllocation:
    """Starts a adaptive topic allocation in status open."""
    return AdaptiveTopicAllocation(
        code=code,
        title=title,
        owner_id="",
        margin=0.0,
        summary="",
        sequence=0,
        status=AdaptiveTopicAllocationStatus.OPEN,
    )


class AdaptiveTopicAllocationRule(Protocol):
    """A rule a adaptive topic allocation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveTopicAllocation) -> list[str]: ...


@dataclass
class AdaptiveTopicAllocationTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveTopicAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveTopicAllocationCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveTopicAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveTopicAllocationRequiredSummaryRule:
    message: str

    def check(self, item: AdaptiveTopicAllocation) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTopicAllocationCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveTopicAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveTopicAllocationRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveTopicAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTopicAllocationRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveTopicAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTopicAllocationValidator:
    """Runs every rule of a adaptive topic allocation."""

    rules: list[AdaptiveTopicAllocationRule]

    def validate(self, item: AdaptiveTopicAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveTopicAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveTopicAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_topic_allocation_validator() -> AdaptiveTopicAllocationValidator:
    return AdaptiveTopicAllocationValidator(
        rules=[AdaptiveTopicAllocationTitleLengthRule(max_length=1000), AdaptiveTopicAllocationCodeLengthRule(max_length=16), AdaptiveTopicAllocationRequiredSummaryRule(message="adaptive topic allocation needs this field"), AdaptiveTopicAllocationCodePrefixRule(prefix="ACM"), AdaptiveTopicAllocationRequiredTitleRule(message="adaptive topic allocation needs this field"), AdaptiveTopicAllocationRequiredCodeRule(message="adaptive topic allocation needs a value")],
    )


@dataclass
class AdaptiveTopicAllocationView:
    """How screens and exports show a adaptive topic allocation."""

    code: str
    title_text: str
    owner_id_text: str
    margin: str
    summary: str
    sequence_text: str
    status_label: str


def to_adaptive_topic_allocation_view(item: AdaptiveTopicAllocation) -> AdaptiveTopicAllocationView:
    return AdaptiveTopicAllocationView(
        code=item.code,
        title_text=truncate(item.title, 120),
        owner_id_text=item.owner_id,
        margin=format(item.margin, ".2f"),
        summary=item.summary,
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_topic_allocation_views(items: list[AdaptiveTopicAllocation]) -> list[AdaptiveTopicAllocationView]:
    views: list[AdaptiveTopicAllocationView] = []
    for item in items:
        views.append(to_adaptive_topic_allocation_view(item))
    return views


def sum_adaptive_topic_allocation_view(view: AdaptiveTopicAllocationView) -> float:
    parsed_margin = float(view.margin)
    parsed_sequence = int(view.sequence_text)
    return parsed_margin + float(parsed_sequence)


def adaptive_topic_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23316.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23316.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_topic_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_topic_allocation(score: float) -> str:
    """Names the band a adaptive topic allocation score falls in."""
    if score < 51.1:
        return "medium"
    if score < 55.9:
        return "watch"
    return "elevated"
