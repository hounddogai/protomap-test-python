"""Legacy training run summaries: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.digest.capped_rollback_digest import CappedRollbackDigest
from acme_data.domains.mlops.rollback.digest.strict_rollback_template import strict_rollback_template_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyTrainingRunSummaryStatus(StrEnum):
    """Where a legacy training run summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyTrainingRunSummary:
    """A legacy training run summary. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    owner_id: str
    starts_at: int
    watermark: int
    revision: int
    description: str
    status: LegacyTrainingRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTrainingRunSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyTrainingRunSummaryStatus) -> bool:
        match self.status:
            case LegacyTrainingRunSummaryStatus.NEW:
                return next_ == LegacyTrainingRunSummaryStatus.QUEUED or next_ == LegacyTrainingRunSummaryStatus.FAILED
            case LegacyTrainingRunSummaryStatus.QUEUED:
                match next_:
                    case LegacyTrainingRunSummaryStatus.RUNNING:
                        return True
                return False
            case LegacyTrainingRunSummaryStatus.RUNNING:
                return next_ == LegacyTrainingRunSummaryStatus.FAILED
            case LegacyTrainingRunSummaryStatus.DONE:
                return next_ == LegacyTrainingRunSummaryStatus.FAILED
        return False

    def move_to(self, next_: LegacyTrainingRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy training run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(float(self.revision) + float(self.duration_minutes), 2)

    def copy(self) -> LegacyTrainingRunSummary:
        return LegacyTrainingRunSummary(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            starts_at=self.starts_at,
            watermark=self.watermark,
            revision=self.revision,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_training_run_summary(code: str, title: str) -> LegacyTrainingRunSummary:
    """Starts a legacy training run summary in status new."""
    return LegacyTrainingRunSummary(
        code=code,
        title=title,
        duration_minutes=0,
        owner_id="",
        starts_at=0,
        watermark=0,
        revision=0,
        description="",
        status=LegacyTrainingRunSummaryStatus.NEW,
    )


class LegacyTrainingRunSummaryRule(Protocol):
    """A rule a legacy training run summary must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTrainingRunSummary) -> list[str]: ...


@dataclass
class LegacyTrainingRunSummaryRequiredCodeRule:
    message: str

    def check(self, item: LegacyTrainingRunSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunSummaryDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunSummary) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunSummaryRequiredOwnerIdRule:
    message: str

    def check(self, item: LegacyTrainingRunSummary) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunSummaryValidator:
    """Runs every rule of a legacy training run summary."""

    rules: list[LegacyTrainingRunSummaryRule]

    def validate(self, item: LegacyTrainingRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTrainingRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTrainingRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_training_run_summary_validator() -> LegacyTrainingRunSummaryValidator:
    return LegacyTrainingRunSummaryValidator(
        rules=[LegacyTrainingRunSummaryRequiredCodeRule(message="legacy training run summary needs this field"), LegacyTrainingRunSummaryDescriptionLengthRule(max_length=80), LegacyTrainingRunSummaryRequiredOwnerIdRule(message="legacy training run summary needs an entry")],
    )


@dataclass
class LegacyTrainingRunSummaryView:
    """How screens and exports show a legacy training run summary."""

    code: str
    title: str
    duration_minutes: str
    owner_id_text: str
    starts_at_text: str
    watermark_text: str
    revision_text: str
    description: str
    status_label: str


def to_legacy_training_run_summary_view(item: LegacyTrainingRunSummary) -> LegacyTrainingRunSummaryView:
    return LegacyTrainingRunSummaryView(
        code=truncate(item.code, 80),
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        owner_id_text=truncate(item.owner_id, 64),
        starts_at_text=str(item.starts_at),
        watermark_text=str(item.watermark),
        revision_text=str(item.revision),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_training_run_summary_views(
    items: list[LegacyTrainingRunSummary],
) -> list[LegacyTrainingRunSummaryView]:
    views: list[LegacyTrainingRunSummaryView] = []
    for item in items:
        views.append(to_legacy_training_run_summary_view(item))
    return views


def sum_legacy_training_run_summary_view(view: LegacyTrainingRunSummaryView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_starts_at = int(view.starts_at_text)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_duration_minutes) + float(parsed_starts_at) + float(parsed_watermark)


@dataclass
class LegacyTrainingRunSummaryReport:
    """Totals of legacy training run summaries by title."""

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


def build_legacy_training_run_summary_report(
    title: str,
    items: list[LegacyTrainingRunSummary],
    clock: Clock,
) -> LegacyTrainingRunSummaryReport:
    groups: dict[str, list[LegacyTrainingRunSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyTrainingRunSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return LegacyTrainingRunSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_training_run_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_legacy_training_run_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_rollback_digests_for_summary(items: list[CappedRollbackDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_legacy_training_run_summaries_from_digest(
    items: list[CappedRollbackDigest],
) -> list[LegacyTrainingRunSummary]:
    out: list[LegacyTrainingRunSummary] = []
    for item in items:
        derived = new_legacy_training_run_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_legacy_training_run_summary(item: LegacyTrainingRunSummary) -> float:
    return strict_rollback_template_weight(9, True)
