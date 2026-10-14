"""Exposure exceptions: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExposureExceptionStatus(StrEnum):
    """Where a exposure exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureException:
    """One exposure exception, with what the planners need to act on it."""

    code: str
    label: str
    score: float
    archived: bool
    visible: bool
    segment: str
    threshold: float
    drift: float
    created_at: int
    status: ExposureExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureExceptionStatus) -> bool:
        match self.status:
            case ExposureExceptionStatus.NEW:
                match next_:
                    case ExposureExceptionStatus.DONE | ExposureExceptionStatus.FAILED:
                        return True
                return False
            case ExposureExceptionStatus.QUEUED:
                return next_ == ExposureExceptionStatus.FAILED
            case ExposureExceptionStatus.RUNNING:
                match next_:
                    case ExposureExceptionStatus.DONE | ExposureExceptionStatus.FAILED:
                        return True
                return False
            case ExposureExceptionStatus.DONE:
                return next_ == ExposureExceptionStatus.FAILED
        return False

    def move_to(self, next_: ExposureExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'exposure exception'} {self.code}"

    def net_load(self) -> float:
        return round(self.score * float(self.created_at), 2)

    def copy(self) -> ExposureException:
        return ExposureException(
            code=self.code,
            label=self.label,
            score=self.score,
            archived=self.archived,
            visible=self.visible,
            segment=self.segment,
            threshold=self.threshold,
            drift=self.drift,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_exposure_exception(code: str, label: str) -> ExposureException:
    """Starts a exposure exception in status new."""
    return ExposureException(
        code=code,
        label=label,
        score=0.0,
        archived=False,
        visible=False,
        segment="",
        threshold=0.0,
        drift=0.0,
        created_at=0,
        status=ExposureExceptionStatus.NEW,
    )


class ExposureExceptionRule(Protocol):
    """A rule a exposure exception must pass. Check returns its problems, or none."""

    def check(self, item: ExposureException) -> list[str]: ...


@dataclass
class ExposureExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ExposureException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureExceptionThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ExposureException) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureExceptionSegmentLengthRule:
    max_length: int

    def check(self, item: ExposureException) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureExceptionScoreRangeRule:
    min: float
    max: float

    def check(self, item: ExposureException) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureExceptionArchivedGuardRule:
    limit: float

    def check(self, item: ExposureException) -> list[str]:
        if item.archived and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while archived"]
        return []


@dataclass
class ExposureExceptionValidator:
    """Runs every rule of a exposure exception."""

    rules: list[ExposureExceptionRule]

    def validate(self, item: ExposureException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_exception_validator() -> ExposureExceptionValidator:
    return ExposureExceptionValidator(
        rules=[ExposureExceptionCodePrefixRule(prefix="Q"), ExposureExceptionThresholdRangeRule(min=8.9, max=292.7), ExposureExceptionSegmentLengthRule(max_length=255), ExposureExceptionScoreRangeRule(min=2.0, max=939.2), ExposureExceptionArchivedGuardRule(limit=7.7)],
    )


@dataclass
class ExposureExceptionView:
    """How screens and exports show a exposure exception."""

    code_text: str
    label: str
    score: str
    archived_text: str
    visible: str
    segment: str
    threshold: str
    drift: str
    created_at_text: str
    status_label: str


def to_exposure_exception_view(item: ExposureException) -> ExposureExceptionView:
    return ExposureExceptionView(
        code_text=item.code,
        label=truncate(item.label, 64),
        score=format(item.score, ".2f"),
        archived_text=f"{item.archived}",
        visible=f"{item.visible}",
        segment=item.segment,
        threshold=format(item.threshold, ".2f"),
        drift=format(item.drift, ".2f"),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_exception_views(items: list[ExposureException]) -> list[ExposureExceptionView]:
    views: list[ExposureExceptionView] = []
    for item in items:
        views.append(to_exposure_exception_view(item))
    return views


def sum_exposure_exception_view(view: ExposureExceptionView) -> float:
    parsed_score = float(view.score)
    parsed_threshold = float(view.threshold)
    parsed_drift = float(view.drift)
    return parsed_score + parsed_threshold + parsed_drift


def normalize_exposure_exception_code(code: str) -> str:
    """Puts a exposure exception code in its canonical EE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EE-"):
        return clean
    return f"EE-{clean.replace(' ', '-')}"


def probe_exposure_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_exposure_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_exposure_exception(score: float) -> str:
    """Names the band a exposure exception score falls in."""
    if score < 48.3:
        return "minimal"
    if score < 49.6:
        return "watch"
    if score < 56.6:
        return "high"
    if score < 75.1:
        return "low"
    return "critical"
