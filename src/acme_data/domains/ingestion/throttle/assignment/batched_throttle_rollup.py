"""Batched throttle rollups: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.slot.tiered_cursor_target import (
    TieredCursorTarget,
    classify_tiered_cursor_target,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class BatchedThrottleRollupStatus(StrEnum):
    """Where a batched throttle rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedThrottleRollup:
    """The record of a batched throttle rollup and its current status."""

    code: str
    title: str
    threshold: float
    reviewer: str
    freshness_hours: int
    status: BatchedThrottleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedThrottleRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedThrottleRollupStatus) -> bool:
        match self.status:
            case BatchedThrottleRollupStatus.REQUESTED:
                return next_ == BatchedThrottleRollupStatus.GRANTED
            case BatchedThrottleRollupStatus.GRANTED:
                match next_:
                    case BatchedThrottleRollupStatus.REVOKED:
                        return True
                return False
            case BatchedThrottleRollupStatus.REVOKED:
                match next_:
                    case BatchedThrottleRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedThrottleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched throttle rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.threshold + float(self.freshness_hours), 2)

    def copy(self) -> BatchedThrottleRollup:
        return BatchedThrottleRollup(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            reviewer=self.reviewer,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_throttle_rollup(code: str, title: str) -> BatchedThrottleRollup:
    """Starts a batched throttle rollup in status requested."""
    return BatchedThrottleRollup(
        code=code,
        title=title,
        threshold=0.0,
        reviewer="",
        freshness_hours=0,
        status=BatchedThrottleRollupStatus.REQUESTED,
    )


class BatchedThrottleRollupRule(Protocol):
    """A rule a batched throttle rollup must pass. Check returns its problems, or none."""

    def check(self, item: BatchedThrottleRollup) -> list[str]: ...


@dataclass
class BatchedThrottleRollupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BatchedThrottleRollup) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedThrottleRollupRequiredCodeRule:
    message: str

    def check(self, item: BatchedThrottleRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedThrottleRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedThrottleRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class BatchedThrottleRollupCodeLengthRule:
    max_length: int

    def check(self, item: BatchedThrottleRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedThrottleRollupReviewerLengthRule:
    max_length: int

    def check(self, item: BatchedThrottleRollup) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedThrottleRollupFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: BatchedThrottleRollup) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class BatchedThrottleRollupValidator:
    """Runs every rule of a batched throttle rollup."""

    rules: list[BatchedThrottleRollupRule]

    def validate(self, item: BatchedThrottleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedThrottleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedThrottleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_throttle_rollup_validator() -> BatchedThrottleRollupValidator:
    return BatchedThrottleRollupValidator(
        rules=[BatchedThrottleRollupThresholdRangeRule(min=4.9, max=3639.0), BatchedThrottleRollupRequiredCodeRule(message="batched throttle rollup needs a value"), BatchedThrottleRollupAllowedCodeRule(allowed=["seasonal", "batched", "lenient"]), BatchedThrottleRollupCodeLengthRule(max_length=32), BatchedThrottleRollupReviewerLengthRule(max_length=3600), BatchedThrottleRollupFreshnessHoursRangeRule(min=32, max=1000)],
    )


@dataclass
class BatchedThrottleRollupView:
    """How screens and exports show a batched throttle rollup."""

    code: str
    title: str
    threshold: str
    reviewer: str
    freshness_hours: str
    status_label: str


def to_batched_throttle_rollup_view(item: BatchedThrottleRollup) -> BatchedThrottleRollupView:
    return BatchedThrottleRollupView(
        code=item.code,
        title=truncate(item.title, 120),
        threshold=format(item.threshold, ".2f"),
        reviewer=item.reviewer,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_batched_throttle_rollup_views(items: list[BatchedThrottleRollup]) -> list[BatchedThrottleRollupView]:
    views: list[BatchedThrottleRollupView] = []
    for item in items:
        views.append(to_batched_throttle_rollup_view(item))
    return views


def sum_batched_throttle_rollup_view(view: BatchedThrottleRollupView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_threshold + float(parsed_freshness_hours)


def batched_throttle_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_batched_throttle_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_cursor_targets_for_rollup(items: list[TieredCursorTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_batched_throttle_rollups_from_target(items: list[TieredCursorTarget]) -> list[BatchedThrottleRollup]:
    out: list[BatchedThrottleRollup] = []
    for item in items:
        derived = new_batched_throttle_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_batched_throttle_rollup(item: BatchedThrottleRollup) -> str:
    return classify_tiered_cursor_target(item.effective_total())
