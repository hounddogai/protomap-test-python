"""Capped replay thresholds: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedReplayThresholdStatus(StrEnum):
    """Where a capped replay threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedReplayThreshold:
    """One capped replay threshold, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    threshold: float
    phone: str
    version: int
    name: str
    bytes_scanned: int
    margin: float
    status: CappedReplayThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedReplayThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedReplayThresholdStatus) -> bool:
        match self.status:
            case CappedReplayThresholdStatus.OPEN:
                return next_ == CappedReplayThresholdStatus.RESOLVED
            case CappedReplayThresholdStatus.IN_REVIEW:
                match next_:
                    case CappedReplayThresholdStatus.ARCHIVED:
                        return True
                return False
            case CappedReplayThresholdStatus.RESOLVED:
                match next_:
                    case CappedReplayThresholdStatus.REOPENED | CappedReplayThresholdStatus.ARCHIVED:
                        return True
                return False
            case CappedReplayThresholdStatus.REOPENED:
                return next_ == CappedReplayThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedReplayThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped replay threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(self.budget - self.threshold, 2)

    def copy(self) -> CappedReplayThreshold:
        return CappedReplayThreshold(
            code=self.code,
            label=self.label,
            budget=self.budget,
            threshold=self.threshold,
            phone=self.phone,
            version=self.version,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_replay_threshold(code: str, label: str) -> CappedReplayThreshold:
    """Starts a capped replay threshold in status open."""
    return CappedReplayThreshold(
        code=code,
        label=label,
        budget=0.0,
        threshold=0.0,
        phone="",
        version=0,
        name="",
        bytes_scanned=0,
        margin=0.0,
        status=CappedReplayThresholdStatus.OPEN,
    )


class CappedReplayThresholdRule(Protocol):
    """A rule a capped replay threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedReplayThreshold) -> list[str]: ...


@dataclass
class CappedReplayThresholdBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedReplayThreshold) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedReplayThresholdRequiredCodeRule:
    message: str

    def check(self, item: CappedReplayThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayThresholdAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: CappedReplayThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is inconsistent"]
        return []


@dataclass
class CappedReplayThresholdRequiredPhoneRule:
    message: str

    def check(self, item: CappedReplayThreshold) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayThresholdVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedReplayThreshold) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedReplayThresholdLabelLengthRule:
    max_length: int

    def check(self, item: CappedReplayThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedReplayThresholdValidator:
    """Runs every rule of a capped replay threshold."""

    rules: list[CappedReplayThresholdRule]

    def validate(self, item: CappedReplayThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedReplayThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedReplayThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_replay_threshold_validator() -> CappedReplayThresholdValidator:
    return CappedReplayThresholdValidator(
        rules=[CappedReplayThresholdBytesScannedRangeRule(min=16, max=86400), CappedReplayThresholdRequiredCodeRule(message="capped replay threshold needs a value"), CappedReplayThresholdAllowedPhoneRule(allowed=["adaptive", "legacy", "scheduled"]), CappedReplayThresholdRequiredPhoneRule(message="capped replay threshold needs a value"), CappedReplayThresholdVersionRangeRule(min=32, max=1000), CappedReplayThresholdLabelLengthRule(max_length=32)],
    )


@dataclass
class CappedReplayThresholdView:
    """How screens and exports show a capped replay threshold."""

    code_text: str
    label: str
    budget: str
    threshold: str
    phone_text: str
    version: str
    name: str
    bytes_scanned_text: str
    margin_text: str
    status_label: str


def to_capped_replay_threshold_view(item: CappedReplayThreshold) -> CappedReplayThresholdView:
    return CappedReplayThresholdView(
        code_text=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        threshold=format(item.threshold, ".2f"),
        phone_text=truncate(item.phone, 80),
        version=str(item.version),
        name=truncate(item.name, 80),
        bytes_scanned_text=str(item.bytes_scanned),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_replay_threshold_views(items: list[CappedReplayThreshold]) -> list[CappedReplayThresholdView]:
    views: list[CappedReplayThresholdView] = []
    for item in items:
        views.append(to_capped_replay_threshold_view(item))
    return views


def sum_capped_replay_threshold_view(view: CappedReplayThresholdView) -> float:
    parsed_budget = float(view.budget)
    parsed_threshold = float(view.threshold)
    parsed_version = int(view.version)
    return parsed_budget + parsed_threshold + float(parsed_version)


def capped_replay_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71028.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71028.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_replay_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
