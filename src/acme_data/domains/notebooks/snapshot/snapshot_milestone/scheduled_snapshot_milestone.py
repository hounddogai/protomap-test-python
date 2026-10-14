"""Scheduled snapshot milestones: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_score.notebook_quota import normalize_notebook_quota_code
from acme_data.domains.notebooks.notebook.notebook_score.seasonal_notebook_score import SeasonalNotebookScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSnapshotMilestoneStatus(StrEnum):
    """Where a scheduled snapshot milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledSnapshotMilestone:
    """A scheduled snapshot milestone. Its code is unique within a tenant."""

    code: str
    title: str
    revision: int
    ceiling: float
    segment: str
    retries: int
    status: ScheduledSnapshotMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotMilestoneStatus) -> bool:
        match self.status:
            case ScheduledSnapshotMilestoneStatus.CREATED:
                match next_:
                    case ScheduledSnapshotMilestoneStatus.VALIDATED | ScheduledSnapshotMilestoneStatus.PUBLISHED:
                        return True
                return False
            case ScheduledSnapshotMilestoneStatus.VALIDATED:
                return next_ == ScheduledSnapshotMilestoneStatus.PUBLISHED or next_ == ScheduledSnapshotMilestoneStatus.RETIRED
            case ScheduledSnapshotMilestoneStatus.PUBLISHED:
                return next_ == ScheduledSnapshotMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledSnapshotMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.revision) + float(self.retries), 2)

    def copy(self) -> ScheduledSnapshotMilestone:
        return ScheduledSnapshotMilestone(
            code=self.code,
            title=self.title,
            revision=self.revision,
            ceiling=self.ceiling,
            segment=self.segment,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_snapshot_milestone(code: str, title: str) -> ScheduledSnapshotMilestone:
    """Starts a scheduled snapshot milestone in status created."""
    return ScheduledSnapshotMilestone(
        code=code,
        title=title,
        revision=0,
        ceiling=0.0,
        segment="",
        retries=0,
        status=ScheduledSnapshotMilestoneStatus.CREATED,
    )


class ScheduledSnapshotMilestoneRule(Protocol):
    """A rule a scheduled snapshot milestone must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotMilestone) -> list[str]: ...


@dataclass
class ScheduledSnapshotMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledSnapshotMilestone) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSnapshotMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSnapshotMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotMilestoneValidator:
    """Runs every rule of a scheduled snapshot milestone."""

    rules: list[ScheduledSnapshotMilestoneRule]

    def validate(self, item: ScheduledSnapshotMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSnapshotMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_milestone_validator() -> ScheduledSnapshotMilestoneValidator:
    return ScheduledSnapshotMilestoneValidator(
        rules=[ScheduledSnapshotMilestoneTitleLengthRule(max_length=86400), ScheduledSnapshotMilestoneRetriesRangeRule(min=16, max=64), ScheduledSnapshotMilestoneRequiredCodeRule(message="scheduled snapshot milestone needs a value"), ScheduledSnapshotMilestoneCodeLengthRule(max_length=1000)],
    )


@dataclass
class ScheduledSnapshotMilestoneView:
    """How screens and exports show a scheduled snapshot milestone."""

    code_text: str
    title: str
    revision: str
    ceiling_text: str
    segment_text: str
    retries_text: str
    status_label: str


def to_scheduled_snapshot_milestone_view(item: ScheduledSnapshotMilestone) -> ScheduledSnapshotMilestoneView:
    return ScheduledSnapshotMilestoneView(
        code_text=item.code,
        title=item.title,
        revision=str(item.revision),
        ceiling_text=format(item.ceiling, ".2f"),
        segment_text=item.segment,
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_snapshot_milestone_views(
    items: list[ScheduledSnapshotMilestone],
) -> list[ScheduledSnapshotMilestoneView]:
    views: list[ScheduledSnapshotMilestoneView] = []
    for item in items:
        views.append(to_scheduled_snapshot_milestone_view(item))
    return views


def sum_scheduled_snapshot_milestone_view(view: ScheduledSnapshotMilestoneView) -> float:
    parsed_revision = int(view.revision)
    parsed_ceiling = float(view.ceiling_text)
    parsed_retries = int(view.retries_text)
    return float(parsed_revision) + parsed_ceiling + float(parsed_retries)


@dataclass
class ScheduledSnapshotMilestoneReport:
    """Totals of scheduled snapshot milestones by segment."""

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


def build_scheduled_snapshot_milestone_report(
    title: str,
    items: list[ScheduledSnapshotMilestone],
    clock: Clock,
) -> ScheduledSnapshotMilestoneReport:
    groups: dict[str, list[ScheduledSnapshotMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledSnapshotMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ScheduledSnapshotMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_snapshot_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-snapshot-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_snapshot_milestone(score: float) -> str:
    """Names the band a scheduled snapshot milestone score falls in."""
    if score < 17.5:
        return "low"
    if score < 28.9:
        return "medium"
    if score < 77.5:
        return "elevated"
    if score < 85.9:
        return "high"
    return "ok"


def summarize_seasonal_notebook_scores_for_milestone(items: list[SeasonalNotebookScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_scheduled_snapshot_milestones_from_score(
    items: list[SeasonalNotebookScore],
) -> list[ScheduledSnapshotMilestone]:
    out: list[ScheduledSnapshotMilestone] = []
    for item in items:
        derived = new_scheduled_snapshot_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_scheduled_snapshot_milestone_extra(item: ScheduledSnapshotMilestone) -> str:
    return normalize_notebook_quota_code(item.code)
