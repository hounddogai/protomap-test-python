"""Notebook profiles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class NotebookProfileStatus(StrEnum):
    """Where a notebook profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookProfile:
    """A notebook profile as the notebook team keeps it."""

    code: str
    label: str
    currency: str
    bytes_scanned: int
    checksum: str
    summary: str
    segment: str
    archived: bool
    floor_value: float
    status: NotebookProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookProfileStatus) -> bool:
        match self.status:
            case NotebookProfileStatus.OPEN:
                match next_:
                    case NotebookProfileStatus.IN_REVIEW | NotebookProfileStatus.REOPENED:
                        return True
                return False
            case NotebookProfileStatus.IN_REVIEW:
                match next_:
                    case NotebookProfileStatus.ARCHIVED:
                        return True
                return False
            case NotebookProfileStatus.RESOLVED:
                return next_ == NotebookProfileStatus.REOPENED or next_ == NotebookProfileStatus.ARCHIVED
            case NotebookProfileStatus.REOPENED:
                match next_:
                    case NotebookProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.bytes_scanned) - self.floor_value, 2)

    def copy(self) -> NotebookProfile:
        return NotebookProfile(
            code=self.code,
            label=self.label,
            currency=self.currency,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            summary=self.summary,
            segment=self.segment,
            archived=self.archived,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_notebook_profile(code: str, label: str) -> NotebookProfile:
    """Starts a notebook profile in status open."""
    return NotebookProfile(
        code=code,
        label=label,
        currency="",
        bytes_scanned=0,
        checksum="",
        summary="",
        segment="",
        archived=False,
        floor_value=0.0,
        status=NotebookProfileStatus.OPEN,
    )


class NotebookProfileRule(Protocol):
    """A rule a notebook profile must pass. Check returns its problems, or none."""

    def check(self, item: NotebookProfile) -> list[str]: ...


@dataclass
class NotebookProfileArchivedGuardRule:
    limit: int

    def check(self, item: NotebookProfile) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class NotebookProfileChecksumLengthRule:
    max_length: int

    def check(self, item: NotebookProfile) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookProfileCodePrefixRule:
    prefix: str

    def check(self, item: NotebookProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookProfileAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: NotebookProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is not allowed"]
        return []


@dataclass
class NotebookProfileValidator:
    """Runs every rule of a notebook profile."""

    rules: list[NotebookProfileRule]

    def validate(self, item: NotebookProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_profile_validator() -> NotebookProfileValidator:
    return NotebookProfileValidator(
        rules=[NotebookProfileArchivedGuardRule(limit=32), NotebookProfileChecksumLengthRule(max_length=86400), NotebookProfileCodePrefixRule(prefix="OPS"), NotebookProfileAllowedSegmentRule(allowed=[])],
    )


class NotebookProfileAdjuster(Protocol):
    """One step of the notebook profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookProfile, value: float) -> float: ...


@dataclass
class RoundingNotebookProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentNotebookProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookProfileEngine:
    """Runs the notebook profile steps in order and keeps a trace of each."""

    steps: list[NotebookProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: NotebookProfile) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_notebook_profile_engine() -> NotebookProfileEngine:
    return NotebookProfileEngine(
        steps=[RoundingNotebookProfileAdjuster(step=0.5), PercentNotebookProfileAdjuster(percent=5.1), TieredNotebookProfileAdjuster(bounds=[3085.0, 4670.0, 5137.0, 8685.0], rates=[1.03, 1.14, 1.17, 0.8])],
        trace=[],
        floor=0.8,
        ceiling=21832.7,
    )


def notebook_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def notebook_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65626.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65626.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_notebook_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_notebook_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
