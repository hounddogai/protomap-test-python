"""Fallback sync run reviews: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.proposal.scheduled_cursor_milestone import (
    ScheduledCursorMilestone,
    normalize_scheduled_cursor_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackSyncRunReviewStatus(StrEnum):
    """Where a fallback sync run review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackSyncRunReview:
    """A fallback sync run review. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    duration_minutes: int
    notes: str
    sequence: int
    bytes_scanned: int
    retries: int
    status: FallbackSyncRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSyncRunReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackSyncRunReviewStatus) -> bool:
        match self.status:
            case FallbackSyncRunReviewStatus.DRAFT:
                match next_:
                    case FallbackSyncRunReviewStatus.ACTIVE:
                        return True
                return False
            case FallbackSyncRunReviewStatus.PENDING:
                match next_:
                    case FallbackSyncRunReviewStatus.SUSPENDED:
                        return True
                return False
            case FallbackSyncRunReviewStatus.ACTIVE:
                match next_:
                    case FallbackSyncRunReviewStatus.SUSPENDED | FallbackSyncRunReviewStatus.CLOSED:
                        return True
                return False
            case FallbackSyncRunReviewStatus.SUSPENDED:
                return next_ == FallbackSyncRunReviewStatus.CLOSED
        return False

    def move_to(self, next_: FallbackSyncRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback sync run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback sync run review'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.duration_minutes) + float(self.retries), 2)

    def copy(self) -> FallbackSyncRunReview:
        return FallbackSyncRunReview(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            sequence=self.sequence,
            bytes_scanned=self.bytes_scanned,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_sync_run_review(code: str, title: str) -> FallbackSyncRunReview:
    """Starts a fallback sync run review in status draft."""
    return FallbackSyncRunReview(
        code=code,
        title=title,
        timezone="",
        duration_minutes=0,
        notes="",
        sequence=0,
        bytes_scanned=0,
        retries=0,
        status=FallbackSyncRunReviewStatus.DRAFT,
    )


class FallbackSyncRunReviewRule(Protocol):
    """A rule a fallback sync run review must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSyncRunReview) -> list[str]: ...


@dataclass
class FallbackSyncRunReviewCodeLengthRule:
    max_length: int

    def check(self, item: FallbackSyncRunReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSyncRunReviewRequiredNotesRule:
    message: str

    def check(self, item: FallbackSyncRunReview) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSyncRunReviewRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackSyncRunReview) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FallbackSyncRunReviewBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FallbackSyncRunReview) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class FallbackSyncRunReviewDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackSyncRunReview) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackSyncRunReviewValidator:
    """Runs every rule of a fallback sync run review."""

    rules: list[FallbackSyncRunReviewRule]

    def validate(self, item: FallbackSyncRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackSyncRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSyncRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_sync_run_review_validator() -> FallbackSyncRunReviewValidator:
    return FallbackSyncRunReviewValidator(
        rules=[FallbackSyncRunReviewCodeLengthRule(max_length=1000), FallbackSyncRunReviewRequiredNotesRule(message="fallback sync run review needs a value"), FallbackSyncRunReviewRetriesRangeRule(min=16, max=32), FallbackSyncRunReviewBytesScannedRangeRule(min=255, max=86400), FallbackSyncRunReviewDurationMinutesRangeRule(min=32, max=80)],
    )


class FallbackSyncRunReviewFactor(Protocol):
    """One step of the fallback sync run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackSyncRunReview, value: float) -> float: ...


@dataclass
class MinimumFallbackSyncRunReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackSyncRunReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleFallbackSyncRunReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackSyncRunReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackSyncRunReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackSyncRunReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackSyncRunReviewEngine:
    """Runs the fallback sync run review steps in order and keeps a trace of each."""

    steps: list[FallbackSyncRunReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackSyncRunReview) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackSyncRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_sync_run_review_engine() -> FallbackSyncRunReviewEngine:
    return FallbackSyncRunReviewEngine(
        steps=[MinimumFallbackSyncRunReviewAdjuster(minimum=43.9), TitleFallbackSyncRunReviewAdjuster(factors={"retail": 0.93, "online": 1.22}), PercentFallbackSyncRunReviewAdjuster(percent=-21.7)],
        trace=[],
        floor=4.0,
        ceiling=89757.9,
    )


@dataclass
class FallbackSyncRunReviewView:
    """How screens and exports show a fallback sync run review."""

    code_text: str
    title: str
    timezone: str
    duration_minutes: str
    notes: str
    sequence: str
    bytes_scanned_text: str
    retries: str
    status_label: str


def to_fallback_sync_run_review_view(item: FallbackSyncRunReview) -> FallbackSyncRunReviewView:
    return FallbackSyncRunReviewView(
        code_text=item.code,
        title=item.title,
        timezone=item.timezone,
        duration_minutes=str(item.duration_minutes),
        notes=item.notes,
        sequence=str(item.sequence),
        bytes_scanned_text=str(item.bytes_scanned),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_sync_run_review_views(items: list[FallbackSyncRunReview]) -> list[FallbackSyncRunReviewView]:
    views: list[FallbackSyncRunReviewView] = []
    for item in items:
        views.append(to_fallback_sync_run_review_view(item))
    return views


def sum_fallback_sync_run_review_view(view: FallbackSyncRunReviewView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_sequence = int(view.sequence)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_duration_minutes) + float(parsed_sequence) + float(parsed_bytes_scanned)


@dataclass
class FallbackSyncRunReviewReport:
    """Totals of fallback sync run reviews by title."""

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


def build_fallback_sync_run_review_report(
    title: str,
    items: list[FallbackSyncRunReview],
    clock: Clock,
) -> FallbackSyncRunReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackSyncRunReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_fallback_sync_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-sync-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_sync_run_review(score: float) -> str:
    """Names the band a fallback sync run review score falls in."""
    if score < 9.9:
        return "minimal"
    if score < 21.9:
        return "medium"
    return "ok"


def fallback_sync_run_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_scheduled_cursor_milestones_for_review(items: list[ScheduledCursorMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_fallback_sync_run_reviews_from_milestone(
    items: list[ScheduledCursorMilestone],
) -> list[FallbackSyncRunReview]:
    out: list[FallbackSyncRunReview] = []
    for item in items:
        derived = new_fallback_sync_run_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_fallback_sync_run_review(item: FallbackSyncRunReview) -> str:
    return normalize_scheduled_cursor_milestone_code(item.code)
