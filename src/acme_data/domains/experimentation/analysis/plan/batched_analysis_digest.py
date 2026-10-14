"""Batched analysis digests: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedAnalysisDigestStatus(StrEnum):
    """Where a batched analysis digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedAnalysisDigest:
    """One batched analysis digest, with what the planners need to act on it."""

    code: str
    name: str
    timezone: str
    version: int
    batch_size: int
    expires_at: int
    status: BatchedAnalysisDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAnalysisDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedAnalysisDigestStatus) -> bool:
        match self.status:
            case BatchedAnalysisDigestStatus.IDLE:
                match next_:
                    case BatchedAnalysisDigestStatus.READY | BatchedAnalysisDigestStatus.STOPPED:
                        return True
                return False
            case BatchedAnalysisDigestStatus.WARMING:
                match next_:
                    case BatchedAnalysisDigestStatus.READY | BatchedAnalysisDigestStatus.STOPPED:
                        return True
                return False
            case BatchedAnalysisDigestStatus.READY:
                return next_ == BatchedAnalysisDigestStatus.DRAINING
            case BatchedAnalysisDigestStatus.DRAINING:
                return next_ == BatchedAnalysisDigestStatus.STOPPED
        return False

    def move_to(self, next_: BatchedAnalysisDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched analysis digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_volume(self) -> float:
        return round(float(self.expires_at) * float(self.version), 2)

    def copy(self) -> BatchedAnalysisDigest:
        return BatchedAnalysisDigest(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            version=self.version,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_analysis_digest(code: str, name: str) -> BatchedAnalysisDigest:
    """Starts a batched analysis digest in status idle."""
    return BatchedAnalysisDigest(
        code=code,
        name=name,
        timezone="",
        version=0,
        batch_size=0,
        expires_at=0,
        status=BatchedAnalysisDigestStatus.IDLE,
    )


class BatchedAnalysisDigestRule(Protocol):
    """A rule a batched analysis digest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAnalysisDigest) -> list[str]: ...


@dataclass
class BatchedAnalysisDigestNameLengthRule:
    max_length: int

    def check(self, item: BatchedAnalysisDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAnalysisDigestCodeLengthRule:
    max_length: int

    def check(self, item: BatchedAnalysisDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAnalysisDigestRequiredTimezoneRule:
    message: str

    def check(self, item: BatchedAnalysisDigest) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAnalysisDigestVersionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAnalysisDigest) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class BatchedAnalysisDigestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAnalysisDigest) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAnalysisDigestValidator:
    """Runs every rule of a batched analysis digest."""

    rules: list[BatchedAnalysisDigestRule]

    def validate(self, item: BatchedAnalysisDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedAnalysisDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAnalysisDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_analysis_digest_validator() -> BatchedAnalysisDigestValidator:
    return BatchedAnalysisDigestValidator(
        rules=[BatchedAnalysisDigestNameLengthRule(max_length=80), BatchedAnalysisDigestCodeLengthRule(max_length=64), BatchedAnalysisDigestRequiredTimezoneRule(message="batched analysis digest needs a value"), BatchedAnalysisDigestVersionRangeRule(min=32, max=3600), BatchedAnalysisDigestExpiresAtRangeRule(min=1000, max=3600)],
    )


@dataclass
class BatchedAnalysisDigestView:
    """How screens and exports show a batched analysis digest."""

    code: str
    name: str
    timezone_text: str
    version: str
    batch_size: str
    expires_at: str
    status_label: str


def to_batched_analysis_digest_view(item: BatchedAnalysisDigest) -> BatchedAnalysisDigestView:
    return BatchedAnalysisDigestView(
        code=item.code,
        name=item.name,
        timezone_text=item.timezone,
        version=str(item.version),
        batch_size=str(item.batch_size),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_analysis_digest_views(items: list[BatchedAnalysisDigest]) -> list[BatchedAnalysisDigestView]:
    views: list[BatchedAnalysisDigestView] = []
    for item in items:
        views.append(to_batched_analysis_digest_view(item))
    return views


def sum_batched_analysis_digest_view(view: BatchedAnalysisDigestView) -> float:
    parsed_version = int(view.version)
    parsed_batch_size = int(view.batch_size)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_version) + float(parsed_batch_size) + float(parsed_expires_at)


@dataclass
class BatchedAnalysisDigestReport:
    """Totals of batched analysis digests by name."""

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


def build_batched_analysis_digest_report(
    title: str,
    items: list[BatchedAnalysisDigest],
    clock: Clock,
) -> BatchedAnalysisDigestReport:
    groups: dict[str, list[BatchedAnalysisDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedAnalysisDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return BatchedAnalysisDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_analysis_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_batched_analysis_digest_code(code: str) -> str:
    """Puts a batched analysis digest code in its canonical BAD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAD-"):
        return clean
    return f"BAD-{clean.replace(' ', '-')}"


def batched_analysis_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54419.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54419.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_analysis_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
