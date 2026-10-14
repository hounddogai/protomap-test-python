"""Fallback feature view requests: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackFeatureViewRequestStatus(StrEnum):
    """Where a fallback feature view request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackFeatureViewRequest:
    """A fallback feature view request. Its code is unique within a tenant."""

    code: str
    title: str
    label: str
    attempts: int
    ceiling: float
    visible: bool
    threshold: float
    expires_at: int
    maximum: float
    description: str
    version: int
    status: FallbackFeatureViewRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackFeatureViewRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackFeatureViewRequestStatus) -> bool:
        match self.status:
            case FallbackFeatureViewRequestStatus.IDLE:
                match next_:
                    case FallbackFeatureViewRequestStatus.WARMING:
                        return True
                return False
            case FallbackFeatureViewRequestStatus.WARMING:
                return next_ == FallbackFeatureViewRequestStatus.DRAINING
            case FallbackFeatureViewRequestStatus.READY:
                return next_ == FallbackFeatureViewRequestStatus.DRAINING or next_ == FallbackFeatureViewRequestStatus.STOPPED
            case FallbackFeatureViewRequestStatus.DRAINING:
                return next_ == FallbackFeatureViewRequestStatus.STOPPED
        return False

    def move_to(self, next_: FallbackFeatureViewRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback feature view request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'fallback feature view request'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.expires_at) - self.maximum, 2)

    def copy(self) -> FallbackFeatureViewRequest:
        return FallbackFeatureViewRequest(
            code=self.code,
            title=self.title,
            label=self.label,
            attempts=self.attempts,
            ceiling=self.ceiling,
            visible=self.visible,
            threshold=self.threshold,
            expires_at=self.expires_at,
            maximum=self.maximum,
            description=self.description,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_feature_view_request(code: str, title: str) -> FallbackFeatureViewRequest:
    """Starts a fallback feature view request in status idle."""
    return FallbackFeatureViewRequest(
        code=code,
        title=title,
        label="",
        attempts=0,
        ceiling=0.0,
        visible=False,
        threshold=0.0,
        expires_at=0,
        maximum=0.0,
        description="",
        version=0,
        status=FallbackFeatureViewRequestStatus.IDLE,
    )


class FallbackFeatureViewRequestRule(Protocol):
    """A rule a fallback feature view request must pass. Check returns its problems, or none."""

    def check(self, item: FallbackFeatureViewRequest) -> list[str]: ...


@dataclass
class FallbackFeatureViewRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: FallbackFeatureViewRequest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class FallbackFeatureViewRequestCodeLengthRule:
    max_length: int

    def check(self, item: FallbackFeatureViewRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackFeatureViewRequestRequiredCodeRule:
    message: str

    def check(self, item: FallbackFeatureViewRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackFeatureViewRequestCodePrefixRule:
    prefix: str

    def check(self, item: FallbackFeatureViewRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackFeatureViewRequestRequiredTitleRule:
    message: str

    def check(self, item: FallbackFeatureViewRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackFeatureViewRequestDescriptionLengthRule:
    max_length: int

    def check(self, item: FallbackFeatureViewRequest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackFeatureViewRequestValidator:
    """Runs every rule of a fallback feature view request."""

    rules: list[FallbackFeatureViewRequestRule]

    def validate(self, item: FallbackFeatureViewRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackFeatureViewRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackFeatureViewRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_feature_view_request_validator() -> FallbackFeatureViewRequestValidator:
    return FallbackFeatureViewRequestValidator(
        rules=[FallbackFeatureViewRequestThresholdRangeRule(min=6.5, max=97.0), FallbackFeatureViewRequestCodeLengthRule(max_length=64), FallbackFeatureViewRequestRequiredCodeRule(message="fallback feature view request needs a value"), FallbackFeatureViewRequestCodePrefixRule(prefix="OPS"), FallbackFeatureViewRequestRequiredTitleRule(message="fallback feature view request needs an entry"), FallbackFeatureViewRequestDescriptionLengthRule(max_length=255)],
    )


@dataclass
class FallbackFeatureViewRequestReport:
    """Totals of fallback feature view requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_feature_view_request_report(
    title: str,
    items: list[FallbackFeatureViewRequest],
    clock: Clock,
) -> FallbackFeatureViewRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackFeatureViewRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_feature_view_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_feature_view_request_code(code: str) -> str:
    """Puts a fallback feature view request code in its canonical FFVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FFVR-"):
        return clean
    return f"FFVR-{clean.replace(' ', '-')}"


def fallback_feature_view_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_feature_view_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36953.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36953.0:
            break
        spent += amount
        accepted += 1
    return accepted
