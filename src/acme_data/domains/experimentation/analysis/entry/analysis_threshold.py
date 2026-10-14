"""Analysis thresholds: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class AnalysisThresholdStatus(StrEnum):
    """Where a analysis threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AnalysisThreshold:
    """A analysis threshold as the analysis team keeps it."""

    code: str
    title: str
    dataset_id: str
    score: float
    pinned: bool
    unit: str
    notes: str
    summary: str
    status: AnalysisThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AnalysisThresholdStatus) -> bool:
        match self.status:
            case AnalysisThresholdStatus.OPEN:
                match next_:
                    case AnalysisThresholdStatus.RESOLVED | AnalysisThresholdStatus.ARCHIVED:
                        return True
                return False
            case AnalysisThresholdStatus.IN_REVIEW:
                match next_:
                    case AnalysisThresholdStatus.ARCHIVED:
                        return True
                return False
            case AnalysisThresholdStatus.RESOLVED:
                match next_:
                    case AnalysisThresholdStatus.REOPENED:
                        return True
                return False
            case AnalysisThresholdStatus.REOPENED:
                return next_ == AnalysisThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: AnalysisThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AnalysisThreshold:
        return AnalysisThreshold(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            score=self.score,
            pinned=self.pinned,
            unit=self.unit,
            notes=self.notes,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_analysis_threshold(code: str, title: str) -> AnalysisThreshold:
    """Starts a analysis threshold in status open."""
    return AnalysisThreshold(
        code=code,
        title=title,
        dataset_id="",
        score=0.0,
        pinned=False,
        unit="",
        notes="",
        summary="",
        status=AnalysisThresholdStatus.OPEN,
    )


class AnalysisThresholdRule(Protocol):
    """A rule a analysis threshold must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisThreshold) -> list[str]: ...


@dataclass
class AnalysisThresholdCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisThresholdDatasetIdLengthRule:
    max_length: int

    def check(self, item: AnalysisThreshold) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisThresholdPinnedGuardRule:
    limit: float

    def check(self, item: AnalysisThreshold) -> list[str]:
        if item.pinned and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AnalysisThresholdRequiredCodeRule:
    message: str

    def check(self, item: AnalysisThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisThresholdTitleLengthRule:
    max_length: int

    def check(self, item: AnalysisThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisThresholdValidator:
    """Runs every rule of a analysis threshold."""

    rules: list[AnalysisThresholdRule]

    def validate(self, item: AnalysisThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_threshold_validator() -> AnalysisThresholdValidator:
    return AnalysisThresholdValidator(
        rules=[AnalysisThresholdCodePrefixRule(prefix="Q"), AnalysisThresholdDatasetIdLengthRule(max_length=1000), AnalysisThresholdPinnedGuardRule(limit=4.7), AnalysisThresholdRequiredCodeRule(message="analysis threshold needs an entry"), AnalysisThresholdTitleLengthRule(max_length=120)],
    )


def merge_analysis_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_analysis_threshold(score: float) -> str:
    """Names the band a analysis threshold score falls in."""
    if score < 17.6:
        return "elevated"
    if score < 20.3:
        return "critical"
    if score < 56.7:
        return "ok"
    return "high"
