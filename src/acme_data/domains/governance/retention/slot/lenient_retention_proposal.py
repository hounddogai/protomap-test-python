"""Lenient retention proposals: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRetentionProposalStatus(StrEnum):
    """Where a lenient retention proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientRetentionProposal:
    """A lenient retention proposal as the retention team keeps it."""

    code: str
    name: str
    created_at: int
    revision: int
    duration_minutes: int
    status: LenientRetentionProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionProposalStatus) -> bool:
        match self.status:
            case LenientRetentionProposalStatus.IDLE:
                return next_ == LenientRetentionProposalStatus.WARMING
            case LenientRetentionProposalStatus.WARMING:
                return next_ == LenientRetentionProposalStatus.READY or next_ == LenientRetentionProposalStatus.DRAINING
            case LenientRetentionProposalStatus.READY:
                match next_:
                    case LenientRetentionProposalStatus.DRAINING | LenientRetentionProposalStatus.STOPPED:
                        return True
                return False
            case LenientRetentionProposalStatus.DRAINING:
                return next_ == LenientRetentionProposalStatus.STOPPED
        return False

    def move_to(self, next_: LenientRetentionProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'lenient retention proposal'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.created_at) * float(self.revision), 2)

    def copy(self) -> LenientRetentionProposal:
        return LenientRetentionProposal(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            revision=self.revision,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_retention_proposal(code: str, name: str) -> LenientRetentionProposal:
    """Starts a lenient retention proposal in status idle."""
    return LenientRetentionProposal(
        code=code,
        name=name,
        created_at=0,
        revision=0,
        duration_minutes=0,
        status=LenientRetentionProposalStatus.IDLE,
    )


class LenientRetentionProposalRule(Protocol):
    """A rule a lenient retention proposal must pass. Check returns its problems, or none."""

    def check(self, item: LenientRetentionProposal) -> list[str]: ...


@dataclass
class LenientRetentionProposalCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientRetentionProposal) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRetentionProposalDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientRetentionProposal) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class LenientRetentionProposalRequiredCodeRule:
    message: str

    def check(self, item: LenientRetentionProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionProposalRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LenientRetentionProposal) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class LenientRetentionProposalCodeLengthRule:
    max_length: int

    def check(self, item: LenientRetentionProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionProposalAllowedNameRule:
    allowed: list[str]

    def check(self, item: LenientRetentionProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class LenientRetentionProposalValidator:
    """Runs every rule of a lenient retention proposal."""

    rules: list[LenientRetentionProposalRule]

    def validate(self, item: LenientRetentionProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRetentionProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRetentionProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_retention_proposal_validator() -> LenientRetentionProposalValidator:
    return LenientRetentionProposalValidator(
        rules=[LenientRetentionProposalCreatedAtRangeRule(min=255, max=3600), LenientRetentionProposalDurationMinutesRangeRule(min=120, max=255), LenientRetentionProposalRequiredCodeRule(message="lenient retention proposal needs this field"), LenientRetentionProposalRevisionRangeRule(min=3600, max=86400), LenientRetentionProposalCodeLengthRule(max_length=80), LenientRetentionProposalAllowedNameRule(allowed=["adaptive"])],
    )


@dataclass
class LenientRetentionProposalReport:
    """Totals of lenient retention proposals by name."""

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


def build_lenient_retention_proposal_report(
    title: str,
    items: list[LenientRetentionProposal],
    clock: Clock,
) -> LenientRetentionProposalReport:
    groups: dict[str, list[LenientRetentionProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRetentionProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return LenientRetentionProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_retention_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def lenient_retention_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_retention_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_lenient_retention_proposal_code(code: str) -> str:
    """Puts a lenient retention proposal code in its canonical LRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRP-"):
        return clean
    return f"LRP-{clean.replace(' ', '-')}"
