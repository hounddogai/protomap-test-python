"""Scheduled snapshot rules: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSnapshotRuleStatus(StrEnum):
    """Where a scheduled snapshot rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledSnapshotRule:
    """A scheduled snapshot rule as the snapshot team keeps it."""

    code: str
    label: str
    summary: str
    segment: str
    attempts: int
    limit: int
    checksum: str
    title: str
    watermark: int
    status: ScheduledSnapshotRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotRuleStatus) -> bool:
        match self.status:
            case ScheduledSnapshotRuleStatus.PROPOSED:
                return next_ == ScheduledSnapshotRuleStatus.APPROVED or next_ == ScheduledSnapshotRuleStatus.REJECTED
            case ScheduledSnapshotRuleStatus.APPROVED:
                return next_ == ScheduledSnapshotRuleStatus.WITHDRAWN
            case ScheduledSnapshotRuleStatus.REJECTED:
                return next_ == ScheduledSnapshotRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledSnapshotRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) - float(self.attempts), 2)

    def copy(self) -> ScheduledSnapshotRule:
        return ScheduledSnapshotRule(
            code=self.code,
            label=self.label,
            summary=self.summary,
            segment=self.segment,
            attempts=self.attempts,
            limit=self.limit,
            checksum=self.checksum,
            title=self.title,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_snapshot_rule(code: str, label: str) -> ScheduledSnapshotRule:
    """Starts a scheduled snapshot rule in status proposed."""
    return ScheduledSnapshotRule(
        code=code,
        label=label,
        summary="",
        segment="",
        attempts=0,
        limit=0,
        checksum="",
        title="",
        watermark=0,
        status=ScheduledSnapshotRuleStatus.PROPOSED,
    )


class ScheduledSnapshotRuleRule(Protocol):
    """A rule a scheduled snapshot rule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotRule) -> list[str]: ...


@dataclass
class ScheduledSnapshotRuleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledSnapshotRule) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSnapshotRuleRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSnapshotRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotRuleRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledSnapshotRule) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotRuleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledSnapshotRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledSnapshotRuleLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotRuleValidator:
    """Runs every rule of a scheduled snapshot rule."""

    rules: list[ScheduledSnapshotRuleRule]

    def validate(self, item: ScheduledSnapshotRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledSnapshotRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_rule_validator() -> ScheduledSnapshotRuleValidator:
    return ScheduledSnapshotRuleValidator(
        rules=[ScheduledSnapshotRuleWatermarkRangeRule(min=32, max=32), ScheduledSnapshotRuleRequiredCodeRule(message="scheduled snapshot rule needs a value"), ScheduledSnapshotRuleRequiredSegmentRule(message="scheduled snapshot rule needs a value"), ScheduledSnapshotRuleCodePrefixRule(prefix="Q"), ScheduledSnapshotRuleLabelLengthRule(max_length=16)],
    )


@dataclass
class ScheduledSnapshotRuleReport:
    """Totals of scheduled snapshot rules by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_snapshot_rule_report(
    title: str,
    items: list[ScheduledSnapshotRule],
    clock: Clock,
) -> ScheduledSnapshotRuleReport:
    groups: dict[str, list[ScheduledSnapshotRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledSnapshotRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return ScheduledSnapshotRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_snapshot_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_scheduled_snapshot_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-snapshot-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_snapshot_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
