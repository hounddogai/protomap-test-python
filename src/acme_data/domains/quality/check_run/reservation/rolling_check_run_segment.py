"""Rolling check run segments: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingCheckRunSegmentStatus(StrEnum):
    """Where a rolling check run segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingCheckRunSegment:
    """A rolling check run segment as the check run team keeps it."""

    code: str
    label: str
    tags: list[str]
    phone: str
    locale: str
    expires_at: int
    title: str
    checksum: str
    status: RollingCheckRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCheckRunSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingCheckRunSegmentStatus) -> bool:
        match self.status:
            case RollingCheckRunSegmentStatus.DRAFT:
                return next_ == RollingCheckRunSegmentStatus.ACTIVE or next_ == RollingCheckRunSegmentStatus.CLOSED
            case RollingCheckRunSegmentStatus.PENDING:
                match next_:
                    case RollingCheckRunSegmentStatus.CLOSED:
                        return True
                return False
            case RollingCheckRunSegmentStatus.ACTIVE:
                match next_:
                    case RollingCheckRunSegmentStatus.SUSPENDED | RollingCheckRunSegmentStatus.CLOSED:
                        return True
                return False
            case RollingCheckRunSegmentStatus.SUSPENDED:
                return next_ == RollingCheckRunSegmentStatus.CLOSED
        return False

    def move_to(self, next_: RollingCheckRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling check run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rolling check run segment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> RollingCheckRunSegment:
        return RollingCheckRunSegment(
            code=self.code,
            label=self.label,
            tags=self.tags,
            phone=self.phone,
            locale=self.locale,
            expires_at=self.expires_at,
            title=self.title,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_check_run_segment(code: str, label: str) -> RollingCheckRunSegment:
    """Starts a rolling check run segment in status draft."""
    return RollingCheckRunSegment(
        code=code,
        label=label,
        tags=[],
        phone="",
        locale="",
        expires_at=0,
        title="",
        checksum="",
        status=RollingCheckRunSegmentStatus.DRAFT,
    )


class RollingCheckRunSegmentRule(Protocol):
    """A rule a rolling check run segment must pass. Check returns its problems, or none."""

    def check(self, item: RollingCheckRunSegment) -> list[str]: ...


@dataclass
class RollingCheckRunSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingCheckRunSegment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class RollingCheckRunSegmentRequiredLocaleRule:
    message: str

    def check(self, item: RollingCheckRunSegment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCheckRunSegmentLabelLengthRule:
    max_length: int

    def check(self, item: RollingCheckRunSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCheckRunSegmentLocaleLengthRule:
    max_length: int

    def check(self, item: RollingCheckRunSegment) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCheckRunSegmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RollingCheckRunSegment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RollingCheckRunSegmentValidator:
    """Runs every rule of a rolling check run segment."""

    rules: list[RollingCheckRunSegmentRule]

    def validate(self, item: RollingCheckRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCheckRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCheckRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_check_run_segment_validator() -> RollingCheckRunSegmentValidator:
    return RollingCheckRunSegmentValidator(
        rules=[RollingCheckRunSegmentExpiresAtRangeRule(min=32, max=86400), RollingCheckRunSegmentRequiredLocaleRule(message="rolling check run segment needs this field"), RollingCheckRunSegmentLabelLengthRule(max_length=32), RollingCheckRunSegmentLocaleLengthRule(max_length=64), RollingCheckRunSegmentTagsLimitRule(max_count=32, banned=["strict", "tiered", "manual"])],
    )


@dataclass
class RollingCheckRunSegmentReport:
    """Totals of rolling check run segments by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rolling_check_run_segment_report(
    title: str,
    items: list[RollingCheckRunSegment],
    clock: Clock,
) -> RollingCheckRunSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingCheckRunSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_check_run_segment_code(code: str) -> str:
    """Puts a rolling check run segment code in its canonical RCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRS-"):
        return clean
    return f"RCRS-{clean.replace(' ', '-')}"


def rolling_check_run_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_rolling_check_run_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-check-run-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_check_run_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
