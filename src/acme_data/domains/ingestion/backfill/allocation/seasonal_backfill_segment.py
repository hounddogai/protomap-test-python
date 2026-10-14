"""Seasonal backfill segments: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.group.primary_backfill_baseline import (
    PrimaryBackfillBaseline,
    normalize_primary_backfill_baseline_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalBackfillSegmentStatus(StrEnum):
    """Where a seasonal backfill segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalBackfillSegment:
    """The record of a seasonal backfill segment and its current status."""

    code: str
    name: str
    owner_id: str
    duration_minutes: int
    priority: int
    status: SeasonalBackfillSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBackfillSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBackfillSegmentStatus) -> bool:
        match self.status:
            case SeasonalBackfillSegmentStatus.PLANNED:
                return next_ == SeasonalBackfillSegmentStatus.COMPLETED
            case SeasonalBackfillSegmentStatus.SCHEDULED:
                return next_ == SeasonalBackfillSegmentStatus.COMPLETED or next_ == SeasonalBackfillSegmentStatus.CANCELLED
            case SeasonalBackfillSegmentStatus.IN_PROGRESS:
                return next_ == SeasonalBackfillSegmentStatus.COMPLETED or next_ == SeasonalBackfillSegmentStatus.CANCELLED
            case SeasonalBackfillSegmentStatus.COMPLETED:
                match next_:
                    case SeasonalBackfillSegmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalBackfillSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal backfill segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.priority) - float(self.duration_minutes), 2)

    def copy(self) -> SeasonalBackfillSegment:
        return SeasonalBackfillSegment(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_backfill_segment(code: str, name: str) -> SeasonalBackfillSegment:
    """Starts a seasonal backfill segment in status planned."""
    return SeasonalBackfillSegment(
        code=code,
        name=name,
        owner_id="",
        duration_minutes=0,
        priority=0,
        status=SeasonalBackfillSegmentStatus.PLANNED,
    )


class SeasonalBackfillSegmentRule(Protocol):
    """A rule a seasonal backfill segment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBackfillSegment) -> list[str]: ...


@dataclass
class SeasonalBackfillSegmentCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalBackfillSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalBackfillSegmentRequiredCodeRule:
    message: str

    def check(self, item: SeasonalBackfillSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBackfillSegmentRequiredNameRule:
    message: str

    def check(self, item: SeasonalBackfillSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBackfillSegmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: SeasonalBackfillSegment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBackfillSegmentValidator:
    """Runs every rule of a seasonal backfill segment."""

    rules: list[SeasonalBackfillSegmentRule]

    def validate(self, item: SeasonalBackfillSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalBackfillSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBackfillSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_backfill_segment_validator() -> SeasonalBackfillSegmentValidator:
    return SeasonalBackfillSegmentValidator(
        rules=[SeasonalBackfillSegmentCodePrefixRule(prefix="X"), SeasonalBackfillSegmentRequiredCodeRule(message="seasonal backfill segment needs this field"), SeasonalBackfillSegmentRequiredNameRule(message="seasonal backfill segment needs a value"), SeasonalBackfillSegmentOwnerIdLengthRule(max_length=64)],
    )


def merge_seasonal_backfill_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_backfill_segment_code(code: str) -> str:
    """Puts a seasonal backfill segment code in its canonical SBS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBS-"):
        return clean
    return f"SBS-{clean.replace(' ', '-')}"


def probe_seasonal_backfill_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-backfill-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_backfill_baselines_for_segment(items: list[PrimaryBackfillBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_seasonal_backfill_segments_from_baseline(
    items: list[PrimaryBackfillBaseline],
) -> list[SeasonalBackfillSegment]:
    out: list[SeasonalBackfillSegment] = []
    for item in items:
        derived = new_seasonal_backfill_segment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_seasonal_backfill_segment(item: SeasonalBackfillSegment) -> str:
    return normalize_primary_backfill_baseline_code(item.code)
