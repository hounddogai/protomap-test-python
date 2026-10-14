"""Seasonal tag policy entries: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_checkpoint.primary_classification_quota import (
    normalize_primary_classification_quota_code,
)
from acme_data.domains.catalogops.classification.classification_checkpoint.seasonal_classification_policy import (
    SeasonalClassificationPolicy,
)
from acme_data.domains.catalogops.tag_policy.policy_entry.default_tag_policy_snapshot import (
    default_tag_policy_snapshot_weight,
)
from acme_data.domains.catalogops.tag_policy.policy_entry.tag_policy_override import TagPolicyOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalTagPolicyEntryStatus(StrEnum):
    """Where a seasonal tag policy entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalTagPolicyEntry:
    """The record of a seasonal tag policy entry and its current status."""

    code: str
    label: str
    visible: bool
    tags: list[str]
    null_ratio: float
    starts_at: int
    revision: int
    window_days: int
    maximum: float
    ceiling: float
    segment: str
    status: SeasonalTagPolicyEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTagPolicyEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTagPolicyEntryStatus) -> bool:
        match self.status:
            case SeasonalTagPolicyEntryStatus.OPEN:
                return next_ == SeasonalTagPolicyEntryStatus.REOPENED or next_ == SeasonalTagPolicyEntryStatus.ARCHIVED
            case SeasonalTagPolicyEntryStatus.IN_REVIEW:
                match next_:
                    case SeasonalTagPolicyEntryStatus.RESOLVED | SeasonalTagPolicyEntryStatus.ARCHIVED:
                        return True
                return False
            case SeasonalTagPolicyEntryStatus.RESOLVED:
                return next_ == SeasonalTagPolicyEntryStatus.REOPENED
            case SeasonalTagPolicyEntryStatus.REOPENED:
                return next_ == SeasonalTagPolicyEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalTagPolicyEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal tag policy entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'seasonal tag policy entry'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(float(self.revision) - self.ceiling, 2)

    def copy(self) -> SeasonalTagPolicyEntry:
        return SeasonalTagPolicyEntry(
            code=self.code,
            label=self.label,
            visible=self.visible,
            tags=self.tags,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            revision=self.revision,
            window_days=self.window_days,
            maximum=self.maximum,
            ceiling=self.ceiling,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_tag_policy_entry(code: str, label: str) -> SeasonalTagPolicyEntry:
    """Starts a seasonal tag policy entry in status open."""
    return SeasonalTagPolicyEntry(
        code=code,
        label=label,
        visible=False,
        tags=[],
        null_ratio=0.0,
        starts_at=0,
        revision=0,
        window_days=0,
        maximum=0.0,
        ceiling=0.0,
        segment="",
        status=SeasonalTagPolicyEntryStatus.OPEN,
    )


class SeasonalTagPolicyEntryRule(Protocol):
    """A rule a seasonal tag policy entry must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTagPolicyEntry) -> list[str]: ...


@dataclass
class SeasonalTagPolicyEntrySegmentLengthRule:
    max_length: int

    def check(self, item: SeasonalTagPolicyEntry) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTagPolicyEntryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SeasonalTagPolicyEntry) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SeasonalTagPolicyEntryRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalTagPolicyEntry) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalTagPolicyEntryCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalTagPolicyEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTagPolicyEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalTagPolicyEntry) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalTagPolicyEntryCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalTagPolicyEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalTagPolicyEntryValidator:
    """Runs every rule of a seasonal tag policy entry."""

    rules: list[SeasonalTagPolicyEntryRule]

    def validate(self, item: SeasonalTagPolicyEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalTagPolicyEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTagPolicyEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_tag_policy_entry_validator() -> SeasonalTagPolicyEntryValidator:
    return SeasonalTagPolicyEntryValidator(
        rules=[SeasonalTagPolicyEntrySegmentLengthRule(max_length=80), SeasonalTagPolicyEntryTagsLimitRule(max_count=1000, banned=["capped"]), SeasonalTagPolicyEntryRevisionRangeRule(min=64, max=255), SeasonalTagPolicyEntryCodeLengthRule(max_length=1000), SeasonalTagPolicyEntryStartsAtRangeRule(min=32, max=120), SeasonalTagPolicyEntryCodePrefixRule(prefix="REF")],
    )


@dataclass
class SeasonalTagPolicyEntryReport:
    """Totals of seasonal tag policy entries by segment."""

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


def build_seasonal_tag_policy_entry_report(
    title: str,
    items: list[SeasonalTagPolicyEntry],
    clock: Clock,
) -> SeasonalTagPolicyEntryReport:
    groups: dict[str, list[SeasonalTagPolicyEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalTagPolicyEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return SeasonalTagPolicyEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_tag_policy_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_seasonal_tag_policy_entry_code(code: str) -> str:
    """Puts a seasonal tag policy entry code in its canonical STPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STPE-"):
        return clean
    return f"STPE-{clean.replace(' ', '-')}"


def summarize_tag_policy_overrides_for_entry(items: list[TagPolicyOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_seasonal_tag_policy_entries_from_override(
    items: list[TagPolicyOverride],
) -> list[SeasonalTagPolicyEntry]:
    out: list[SeasonalTagPolicyEntry] = []
    for item in items:
        derived = new_seasonal_tag_policy_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_seasonal_tag_policy_entry(item: SeasonalTagPolicyEntry) -> float:
    return default_tag_policy_snapshot_weight(9, True)


def summarize_seasonal_classification_policies_for_entry(
    items: list[SeasonalClassificationPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_seasonal_tag_policy_entries_from_policy(
    items: list[SeasonalClassificationPolicy],
) -> list[SeasonalTagPolicyEntry]:
    out: list[SeasonalTagPolicyEntry] = []
    for item in items:
        derived = new_seasonal_tag_policy_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_seasonal_tag_policy_entry(item: SeasonalTagPolicyEntry) -> str:
    return normalize_primary_classification_quota_code(item.code)
