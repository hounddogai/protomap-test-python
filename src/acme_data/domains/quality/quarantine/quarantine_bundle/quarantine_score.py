"""Quarantine scores: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class QuarantineScoreStatus(StrEnum):
    """Where a quarantine score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineScore:
    """A quarantine score. Its code is unique within a tenant."""

    code: str
    name: str
    threshold: float
    label: str
    bytes_scanned: int
    status: QuarantineScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineScoreStatus) -> bool:
        match self.status:
            case QuarantineScoreStatus.PLANNED:
                match next_:
                    case QuarantineScoreStatus.COMPLETED | QuarantineScoreStatus.CANCELLED:
                        return True
                return False
            case QuarantineScoreStatus.SCHEDULED:
                return next_ == QuarantineScoreStatus.COMPLETED or next_ == QuarantineScoreStatus.CANCELLED
            case QuarantineScoreStatus.IN_PROGRESS:
                match next_:
                    case QuarantineScoreStatus.CANCELLED:
                        return True
                return False
            case QuarantineScoreStatus.COMPLETED:
                return next_ == QuarantineScoreStatus.CANCELLED
        return False

    def move_to(self, next_: QuarantineScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(self.threshold - float(self.bytes_scanned), 2)

    def copy(self) -> QuarantineScore:
        return QuarantineScore(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_quarantine_score(code: str, name: str) -> QuarantineScore:
    """Starts a quarantine score in status planned."""
    return QuarantineScore(
        code=code,
        name=name,
        threshold=0.0,
        label="",
        bytes_scanned=0,
        status=QuarantineScoreStatus.PLANNED,
    )


class QuarantineScoreRule(Protocol):
    """A rule a quarantine score must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineScore) -> list[str]: ...


@dataclass
class QuarantineScoreRequiredCodeRule:
    message: str

    def check(self, item: QuarantineScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineScoreRequiredNameRule:
    message: str

    def check(self, item: QuarantineScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QuarantineScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class QuarantineScoreValidator:
    """Runs every rule of a quarantine score."""

    rules: list[QuarantineScoreRule]

    def validate(self, item: QuarantineScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_score_validator() -> QuarantineScoreValidator:
    return QuarantineScoreValidator(
        rules=[QuarantineScoreRequiredCodeRule(message="quarantine score needs this field"), QuarantineScoreRequiredNameRule(message="quarantine score needs a value"), QuarantineScoreAllowedCodeRule(allowed=[])],
    )


def quarantine_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_quarantine_score_code(code: str) -> str:
    """Puts a quarantine score code in its canonical QS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QS-"):
        return clean
    return f"QS-{clean.replace(' ', '-')}"


def merge_quarantine_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
