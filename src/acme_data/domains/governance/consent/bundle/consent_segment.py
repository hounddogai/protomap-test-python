"""Consent segments: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentSegmentStatus(StrEnum):
    """Where a consent segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsentSegment:
    """One consent segment, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    pinned: bool
    threshold: float
    weight: float
    title: str
    score: float
    discount: float
    status: ConsentSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsentSegmentStatus) -> bool:
        match self.status:
            case ConsentSegmentStatus.OPEN:
                match next_:
                    case ConsentSegmentStatus.ARCHIVED:
                        return True
                return False
            case ConsentSegmentStatus.IN_REVIEW:
                return next_ == ConsentSegmentStatus.REOPENED
            case ConsentSegmentStatus.RESOLVED:
                return next_ == ConsentSegmentStatus.REOPENED
            case ConsentSegmentStatus.REOPENED:
                return next_ == ConsentSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsentSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consent segment'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.weight + self.threshold, 2)

    def copy(self) -> ConsentSegment:
        return ConsentSegment(
            code=self.code,
            name=self.name,
            retries=self.retries,
            pinned=self.pinned,
            threshold=self.threshold,
            weight=self.weight,
            title=self.title,
            score=self.score,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consent_segment(code: str, name: str) -> ConsentSegment:
    """Starts a consent segment in status open."""
    return ConsentSegment(
        code=code,
        name=name,
        retries=0,
        pinned=False,
        threshold=0.0,
        weight=0.0,
        title="",
        score=0.0,
        discount=0.0,
        status=ConsentSegmentStatus.OPEN,
    )


class ConsentSegmentRule(Protocol):
    """A rule a consent segment must pass. Check returns its problems, or none."""

    def check(self, item: ConsentSegment) -> list[str]: ...


@dataclass
class ConsentSegmentPinnedGuardRule:
    limit: int

    def check(self, item: ConsentSegment) -> list[str]:
        if item.pinned and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ConsentSegmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ConsentSegment) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ConsentSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ConsentSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class ConsentSegmentValidator:
    """Runs every rule of a consent segment."""

    rules: list[ConsentSegmentRule]

    def validate(self, item: ConsentSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_segment_validator() -> ConsentSegmentValidator:
    return ConsentSegmentValidator(
        rules=[ConsentSegmentPinnedGuardRule(limit=1000), ConsentSegmentThresholdRangeRule(min=2.8, max=986.5), ConsentSegmentAllowedTitleRule(allowed=["strict", "global"])],
    )


@dataclass
class ConsentSegmentReport:
    """Totals of consent segments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_consent_segment_report(title: str, items: list[ConsentSegment], clock: Clock) -> ConsentSegmentReport:
    groups: dict[str, list[ConsentSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ConsentSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_consent_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def consent_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_consent_segment(score: float) -> str:
    """Names the band a consent segment score falls in."""
    if score < 61.8:
        return "critical"
    if score < 81.6:
        return "high"
    return "watch"
